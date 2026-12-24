# AGENTS.md — Rules for coding agents on Ḥayāh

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

These rules apply to every change an agent makes in this repository. They sit on top of the project documents,
which are the source of truth:

| Document | Decides |
|---|---|
| `CLAUDE.md` | What exists, product scope, day-to-day conventions, run / test commands |
| `DESIGN.md` | Visual design and UX: tokens, components, states, accessibility, print |
| `ARCHITECTURE.md` | Stack, layers, module boundaries, security, environments, deployment |
| `DATABASE.md` | Data model, conventions, ownership, constraints, indexes, migrations, privacy |
| `API.md` | Endpoints, authentication / authorisation, request / error conventions, integrations |

For the full Saudi-aligned target enterprise HIS module catalogue, see [`vision.md`](vision.md).

Every document opens with the same **Document map** (what each file holds and when to update it). To change
it, edit `scripts/sync_doc_map.py` and run `.venv/Scripts/python scripts/sync_doc_map.py` – never edit one copy by
hand. A new project document is added to that script's `DOCS` list.

When a rule here and a project document disagree, the document wins and this file is corrected in the same
change. When the code and a document disagree, say so to the user; don't silently "fix" either side.

---

## 1. Before changing anything

1. **Read first.** Open the files you will touch and the module that owns the data (see `DATABASE.md` §3).
   Search for an existing helper, engine function, template partial or CSS class before writing a new one.
2. **Find the pattern.** Locate the closest existing feature (a similar list, form, worklist, print view or
   migration) and follow it. Consistency beats a locally "better" approach.
3. **Confirm scope.** Do what was asked. Note unrelated problems you see and report them; don't fix them in the
   same change unless asked (a security hole you discover is the exception: report it at once and propose the
   fix).
4. **Ask when the decision is the user's** (product behaviour, wording of clinical rules, anything irreversible).
   Don't ask about things the documents or the code already answer.

---

## 2. Code quality and naming

- Python 3, standard library + Flask only. Plain functions; classes only where they already exist or hold state
  that needs them.
- Names follow the existing vocabulary: hospital terms from `DESIGN.md` §4 (Encounter, MRN, Admission, Nursing
  station, Order, Result, Invoice) and table / column names from `DATABASE.md`. The same thing has the same name
  in SQL, Python, templates and UI text.
- Python: `snake_case` functions and variables, `UPPER_CASE` constants, short module-level docstrings for
  non-obvious functions (one line saying what and why, not how).
- Endpoints: `<blueprint>.<verb_or_noun>` (`adt.admission_slip`, `nursing.execute_orders`); URLs follow
  `API.md` §2.
- Keep functions focused; when a module passes ~1,500 lines, propose splitting it into a package that keeps the
  blueprint names (`ARCHITECTURE.md` §5) rather than growing it further.
- Comments explain intent or a non-obvious rule ("closed visits stay editable until 23:59"), never restate code.
  Don't leave commented-out code, debug prints or TODOs without an owner.
- Match the file's existing formatting (4-space indent, line length similar to the neighbours, double quotes).

---

## 3. Project and folder structure

- Application code lives in `hms/`; one module per area, shared rules in engine modules (`inventory.py`,
  `diagnostics.py`, `orders.py`, `billing.py`, `ipd/__init__.py`, `blood_bank/__init__.py`, `cssd/__init__.py`,
  `allergies.py`, `interactions.py`, `critical.py`, `ews.py`, `order_sets.py`, `ot_tariff.py`, `recycle.py`). Don't
  create new top-level folders or new layers.
- Templates in `hms/templates/<area>/`; partials start with `_`; prints extend `print_base.html`; pages extend
  `base.html`.
- Static files: one stylesheet `hms/static/style.css`; one JavaScript file per interactive feature in
  `hms/static/`.
- New module: blueprint in `hms/<area>.py`, registered in `create_app`, menu and actions added to `MODULES` in
  `hms/modules.py`, privilege grant for existing users in `db.migrate()` (a `had_<thing>` check).
- Runtime data stays in `instance/` (never committed): database, uploads, logs, secret key.
- Scratch scripts, demo databases and generated helpers go in the agent's scratch directory, not the repo.

---

## 4. Reuse before you write

Use what exists:

| Need | Reuse |
|---|---|
| Privilege checks | `@requires(menu, action)`, `require()`, `can()` (templates) |
| Write trail | `audit(action, entity, id)` from `hms/db.py` |
| Delete a record entered in error | `hms/recycle.py` (soft delete), never `DELETE` |
| Stock, batches, taxes, document lines | `inventory.py` engine; `templates/inv/` list / form / view + `static/inv_lines.js` |
| Ordering services / prescribing | `orders.place_services`, `emr.check_prescription`, `emr/_rx_form.html` |
| Allergy / interaction checks | `allergies.check` / `allergies.matches`, `interactions.check` |
| Diagnostics workflow | `diagnostics.py` (results, authorisation levels, files) |
| Bed location SQL | `ipd.loc_join()` / `LOC_COLS`, `ipd.bed_label()` |
| Barcodes | `barcode.code128_svg()` |
| Dates in templates | `nice_date`, `age()`, `today()` |
| Status badges | `_macros.html` `status_badge`, `STATUS_CLASS` |
| Dropdown values | `lookups` table (Master → Settings), not hard-coded lists |
| UI pieces | Components in `DESIGN.md` §7 and their existing CSS classes (`card`, `btn`, `badge`, `toolbar`, `kv`, `grid`, …) |

Never copy-paste a block of logic into a second module; move it to the owning engine and call it from both.
Don't introduce a parallel way of doing something that already has a way.

---

## 5. Dependencies

- Runtime dependencies are Flask and its own dependencies; tests use pytest. That's the whole list.
- Adding a dependency needs the user's approval first, with: what it replaces, why the standard library or
  existing code can't do it, its licence and maintenance status. Pin it in `requirements.txt`.
- No front-end frameworks, bundlers, CSS frameworks, ORMs, task queues or CDN-hosted assets (the CSP and the
  offline LAN deployment forbid external resources).
- Never install packages globally or modify `.venv` beyond `pip install -r requirements.txt`.

---

## 6. Type safety and data handling

The codebase is untyped Python; safety comes from explicit conversion at the boundary and from the database.

- Convert request input at the edge: `request.args.get(name, type=int)`, `request.form.get(...)` then validate.
  Never pass raw request values into SQL or business logic unchecked.
- Validate type, range, length and allowed values (lookups / masters) on the server for every field, even when
  the browser also checks.
- Only `hms/dbapi.py` talks to SQLite (tests check it): catch `dbapi.IntegrityError`, look at the schema with `dbapi.columns` /
  `table_exists`; where a database error is swallowed and work goes on, `with db.savepoint():` inside the `try`. Compare with a value
  that may be NULL by `IS [NOT] DISTINCT FROM ?`. `.lastrowid` only after a plain single-row `INSERT INTO … VALUES`, never after
  `INSERT OR IGNORE` (check `rowcount`, then read the id).
- Database rows are `sqlite3.Row`: use `dict(row)` when you need `.get` or mutation.
- Dates as ISO strings (`YYYY-MM-DD`, `YYYY-MM-DD HH:MM:SS`), local time; parse with `date.fromisoformat` /
  `datetime.strptime` and handle `ValueError`.
- Money rounded to 2 decimals at every write; never compare floats for equality.
- Type hints are welcome on new engine functions with non-obvious inputs, but don't annotate files wholesale.
- Keep `CHECK` constraints and code constants in step when you add a status value.

---

## 7. Error handling

- One request = one transaction: engines don't commit; the view commits once at the end. Any exception leaves
  the database unchanged.
- User mistakes and rule refusals produce a flash message that says what happened and what to do
  (`DESIGN.md` §4 wording, §10 states); validation re-renders the form with the entered values.
- Use `abort(403)` / `abort(404)` for access and missing records; never reveal whether a forbidden record exists.
- Don't catch broad exceptions to hide them. Catch only what you can handle; let the rest reach the 500 handler,
  which logs the traceback to `instance/logs/hms.log`.
- Log record ids and context, never patient details, passwords or tokens.

---

## 8. Security and secrets

- **Never** write secrets in code, templates, JavaScript, tests, docs, commit messages, logs or chat: the admin
  password, `HMS_SECRET_KEY`, API keys, provider credentials. Test-only passwords live in the test files and
  apply only to temporary databases.
- Don't read, print or copy `instance/secret_key`, `.env` or real patient data. Use a throwaway database
  (`init_db` + `seed_demo`) for any experiment; never point experiments at `instance/hms.sqlite`.
- Default deny: every endpoint needs a signed-in user (`modules.PUBLIC_ENDPOINTS` covers login, static, pending MFA
  step, language switch, and the token-gated public donor e-questionnaire) and
  the menu's view privilege, unless `modules.py` classifies it (`SHARED_ENDPOINTS`, `SIGNED_IN_ENDPOINTS`,
  `SELF_CHECKED_ENDPOINTS` with its own check); an unclassified endpoint outside every menu is refused with 403.
  Every write route checks its action privilege on the server. Hiding a button is
  never the protection.
- Every POST form includes `<input type="hidden" name="_csrf" value="{{ csrf_token() }}">`; script POSTs send
  `X-CSRF-Token`.
- Parameterised SQL only (`?`). Dynamic table / column names only from code constants.
- Jinja auto-escaping stays on; no `|safe` on user-provided content.
- Uploads: allowed types and size limits as in `API.md` §6; saved under generated names; served through a view
  that checks access to the owning record.
- Don't weaken a security control (CSRF, lockout, headers, cookie flags, privilege checks) to make something
  work; find the proper fix or ask.
- If you discover a vulnerability, stop, tell the user what is exposed and propose a fix with a test.

---

## 9. Database access

- Follow `DATABASE.md` §2 conventions for every new table or column (names, keys, ISO dates, who / when pairs,
  snapshots, soft delete, status `CHECK` lists).
- Schema changes: new tables in `hms/schema.sql` (`CREATE TABLE IF NOT EXISTS`); new columns in `EXTRA_COLUMNS`
  in `hms/db.py`; indexes on added columns and one-time data changes in `db.migrate()` behind a `had_<thing>`
  check taken before `schema.sql` runs. Migrations must be idempotent.
- After any schema change run `scripts/make_pg_schema.py` (writes `hms/pg/schema.json` for PostgreSQL; never edit that file).
- Never rename or drop columns in place; never edit `instance/hms.sqlite` by hand.
- Write only the tables your module owns; for another module's data call its engine (`DATABASE.md` §3).
- Clinical and financial rows copy names, codes and prices at save time; don't join back to masters for history.
- Add an index only for a real query path (filter / join / sort used by a page) and say which one.
- Seeds only fill empty tables; never overwrite data a hospital may have edited.
- After a schema change, update `DATABASE.md` (regenerate the data dictionary) in the same change.

## 10. API and endpoint access

- Pages: GET reads, POST changes, then redirect with a flash (post-redirect-get). No PUT / PATCH / DELETE.
- JSON helpers follow `API.md` §5: same privileges as the calling page, minimum fields, capped results,
  `{"results": [...]}` lists, errors as `{"ok": false, "error": ...}` for new endpoints.
- No personal data in URLs (ids only), no CORS, no calls from the browser to third parties.
- External services only through the outbox / adapter pattern in `API.md` §9, with timeouts and retries; secrets
  from environment variables listed in `API.md` §12.
- New or changed endpoints appear in `API.md` (route catalogue regenerated, conventions respected).

---

## 11. UI changes

- Use `DESIGN.md` tokens and components; no hex colours, new radii or font sizes outside its scales; no new
  component when an existing one fits.
- Patient-safety information (allergy banner, critical results, interaction alerts) is never hidden, made
  dismissible or shown by colour alone.
- Check light and dark mode, 860 px width, keyboard use and print preview for anything printable.
- Verify on a throwaway instance (temporary database, `init_db` + `seed_demo`), never the dev database; stop
  any server you started and reset the viewport afterwards.
- **Arabic (phase 55 / 55b):** every UI text goes through `tr()` (scripts: `hmsT('…')`) and gets an Arabic entry in
  `hms/translations/ar.json`; `flask --app hms i18n-missing` must print nothing (form validation `errors.append("…")` / `problems.append("…")` texts included). Keep the English output identical
  (singular / plural as two keys, not "patient(s)"). A translated `<option>` needs `value="English"`; never compare
  against or post a `tr()` value. Messages (flash, `RuleError`, JSON errors) stay English in code; add a new module to
  `i18n.MESSAGE_MODULES` and its status / type lists to the matching `*_texts()` set. Patient handouts use
  `{% set patient_print = true %}` + `bi()`. Layout uses logical CSS properties only (RTL). IT pages stay English.

---

## 12. Testing

- All tests are in `tests/test_app.py` (pytest + Flask test client, temporary database per test). Run with
  `.venv/Scripts/python -m pytest -q`; the suite must pass before a change is reported done or committed.
- **Development paused after 59b-2 (user, 16 Dec); since then each part was built only on request: CSSD 59c / 59d
  (CSSD complete), the front-office flow, M1 Antenatal Care, the Front Office menu / unregistered bookings (18 Dec)
  and M2 Maternity (20 Dec) – paused again after each.
  The user then approved the front-office flow part (16 Dec, all six items) – built the same day: nurse token call,
  nurse allergy / personal-history intake, the doctor's structured follow-up, a front-office "doctor completed"
  queue (bill services or print order details, book the follow-up, print the prescription, admission link),
  prescription print in the pharmacy, mobile-number input check.**
  The user then approved M1 (17 Dec): Obstetrics / ANC OPD – pregnancy episodes, ANC visits and the antenatal print – built the same day.
  (Until 21 Dec the standing instruction to keep building automatically was suspended.)
  Security rules (21 Dec): every new script call sends `hmsHeaders()` (`static/api.js`: CSRF token + tab key) or it
  gets 403; POST forms get the `_tab` key from common.js (per-tab sign-in, `static/tab_guard.js`); uploads only
  through `uploads.check` / `uploads.send`; CSV exports through `security.csv_writer`; sessions are registered in
  `user_sessions` (sign-out ends them). Tests use `HisClient` (set in the `app` fixture; tests that build their own
  app set `test_client_class = HisClient`).
  Dietary rules (21 Dec, user): the doctor orders the diet (EMR, starts at once); a nurse writes a named doctor's
  order that waits for the dietitian; a dietitian's change of an existing diet needs the doctor's confirmation (EMR,
  or phone + read-back); food-allergy groups must be excluded; extra and companion meals by doctor or nurse.
  Dialysis rules (21 Dec): unknown serology only on the unknown-viral-status chair; signed prescription before the
  first session; one session per patient per shift; the completed session is charged (HD01) on the open visit.
  Gotcha (21 Dec): drive C: filled up during a full test run (every later test errored). Run the full suite with its
  temporary files on D:: `TMP="D:/My HIS/.pytest_cache/tmp" TEMP="D:/My HIS/.pytest_cache/tmp" .venv/Scripts/python -m
  pytest -q -p no:cacheprovider --basetemp="D:/My HIS/.pytest_cache/fullrun"` (`.pytest_cache/` is git-ignored).
  Ambulance & Fleet: AMB-1 to AMB-7 built (22 Dec) – register and readiness checks, transport requests and dispatch,
  crew / competence, ePCR and handover, vehicle stock and charges, maintenance / fuel / compliance, KPIs –
  `IMPLEMENTATION_PLAN.md` → *AMB – Full Ambulance & Fleet module*.
  Dialysis D1–D3 (21 Dec, user): the nephrologist orders dialysis from the EMR (`dialysisdoc`; a new order supersedes,
  sessions per week = ticked weekdays); the unit enrols new orders and books series from the weekdays; check-in opens a
  visit per session (*Dialysis* type, no consultation fee) and insured patients need the insurer's block approval when
  the contract asks (else self pay); each session has a Dialysis bill (DLB) with sections – session, consumables, medicines, labs.
  Built 20–21 Dec (see CLAUDE.md → Built so far and handoff.md 02): maternity / NICU, ICU, clinical pharmacy,
  histopathology, microbiology, mortuary, medical records, rehabilitation, payer contracts, oncology, patient share,
  finance front end (FA1–FA5), general ledger (GL1–GL4), HR & payroll (HR1–HR6), laboratory quality control (LQC).
  **Automatic building resumed (user, 21 Dec 00:40): "Continue building (don't stop) automatically plan next phases, check
  how existing systems are working based on Saudi Market and standards (get help online if needed)"** – keep building the
  next parts without waiting (order in `IMPLEMENTATION_PLAN.md`: BC / CS → finance front-end (receipts, discount
  authority, advances, corporate credit, mada / bank deposit, petty cash) → Finance & GL). A one-time scheduled task
  `his-resume-development` restarts the work at 04:01 on 21 Dec if a session stopped.
- Standing user instructions (15 Dec): (1) keep building the next phases automatically, also after a context reset,
  choosing the recommended option for the Saudi market (MOH, CBAHI, NHIC, CHI, ZATCA, SFDA, SDAIA / PDPL, NCA, HIMSS
  EMRAM) instead of asking, and record each choice in `IMPLEMENTATION_PLAN.md`; (2) after every phase / part, write a
  dated handover section in `handoff.md` (metadata, history, exact changes, errors with cause and fix, state,
  decisions, next steps) and sync `CLAUDE.md` / `GEMINI.md` / `AGENTS.md` / other docs.
- Gotchas (15 Dec): during a full test run never add templates with new `tr()` texts or edit existing files (the
  coverage test reads the disk; create only not-yet-imported Python files); Jinja `x.items` on a dict is the method –
  use `x['items']` or another key; flashed text is HTML-escaped (`'` → `&#39;`) in test assertions; the throwaway demo
  server runs without debug and caches templates (restart it); every new route goes in `API.md` and every menu action
  in `modules.ACTIONS` (tests check both).
  Testing (user, changed 20 Dec): for each part, the changed module's tests plus the app-wide checks
  (`-k "<module words> or i18n or arabic or every_route or route_catalogue or menu_action or inline_code or json_helpers or merge or privilege"`, about 3–4 minutes) before its push; the **full** suite (421 tests, about 48 minutes) once before a group of
  parts is pushed or once a day.
- Every feature or fix gets a test that walks the real workflow through HTTP (sign in, CSRF token, POST,
  check the page / database), plus unit tests for tricky engine rules.
- Every new route must keep the two access tests green: anonymous → redirect to login; user without privileges
  → 403.
- Schema changes get a migration test (old-shape database → `migrate()` → expected data and privileges).
- Don't delete or weaken an existing test to make a change pass. If a test's expectation is genuinely outdated,
  say why when you change it.
- Report results honestly: number passed / failed, and anything not verified.

---

## 13. Documentation

Update in the same change:
- `CLAUDE.md` "Built so far" / "Not built yet" when a feature lands or the plan changes.
- `IMPLEMENTATION_PLAN.md` → *Future development plan*: when a planned phase starts, write it up in full and mark its
  overview row done when it lands; add new ideas there (Track A / B / C), not in scattered notes.
- `DESIGN.md`, `ARCHITECTURE.md`, `DATABASE.md`, `API.md` when their subject changes (new component, layer,
  table / column, endpoint, environment variable).
- `README.md` when installation or operation changes.
- The daily log `Daily Development/Daily Update.md` together with the other documents at each phase / push (one
  heading per day; the day's work, commits and decisions).

Keep documents factual: describe what the code does; mark planned items as future.

---

## 14. Git and change discipline

- Commit and push **only when the user asks**. Work on `main` unless told otherwise.
- One change = one purpose. No drive-by reformatting, renames or refactors in unrelated files.
- Stage files explicitly (never `git add -A` blindly); never commit `instance/`, `.env`, `.venv`, `.claude/`,
  databases, uploads, logs or scratch files.
- Commit messages: imperative subject (≤ 72 characters) saying what changed; a body saying why when it isn't
  obvious; end with the `Co-Authored-By` line required by `CLAUDE.md` when committing with Claude Code (see `GEMINI.md`
  for Google Antigravity / Gemini agents).
- Never rewrite published history (`push --force`, `reset --hard` on pushed commits), skip hooks or disable
  signing.
- Before committing: tests pass, documents updated, `git status` shows only intended files.
- Destructive operations (deleting files, dropping data, mass edits) need the user's explicit go-ahead.

## TM-3 / HHC-4 (23 Dec)

Built by Claude Code on 23 Dec (remote monitoring `rpm.py`, home-care routing in `homecare.py`); see `CLAUDE.md`.
Standing rules for OpenCode's next parts: `CLAUDE.md` → *Rules for OpenCode*. Don't commit: write the
`handoff.md` section and stop for Claude Code's review.

## BIT – Biomedical, IT & Assets (built 23 Dec)

BIT-1 … BIT-7 are built (OpenCode draft, reviewed and rebuilt by Claude Code); see `CLAUDE.md` → *Biomedical, IT &
Assets*. Lesson for every agent: run the module's own tests before the handover – the draft called tables and functions
that don't exist and had no tests for six of the seven parts. Build one part at a time and stop for review.

## FO – Front office gaps (built 23 Dec by Claude Code)

FO-1 … FO-6 are built (`hms/frontdesk.py`, rules in `IMPLEMENTATION_PLAN.md` → *FO – Front office gaps*, summary in
`CLAUDE.md`). Bookings go through `frontdesk.booking_problems`; never insert appointments around it.

## Housekeeping & facilities, report builder / MOH return, patient portal (built 23 Dec by Claude Code)

Rules in `IMPLEMENTATION_PLAN.md` → *HK*, *R*, *P*; summary in `CLAUDE.md`. The patient portal has its own sign-in
(`session["portal"]`): its endpoints are public to the staff access check and each one uses `portal.portal_required`;
never give portal pages the staff `base.html`. Report-builder SQL comes only from `bi_builder.DATASETS`.
