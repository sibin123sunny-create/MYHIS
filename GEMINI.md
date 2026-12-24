# GEMINI.md: start here (Google Antigravity / Gemini agents)

> **Always read [`handoff.md`](handoff.md) first at the start of every session** for the latest handover state, recent errors/fixes, and immediate next steps. Dated sections are appended; the newest (currently **103**) is the last one, and sections 02 / 06 hold the current state and next step.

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

This is **Ḥayāh**, a hospital management system (Flask + SQLite) in `hms/`. It was built with Claude Code, so some
documents are named for Claude, but they apply to every agent working on this repository.

## Read before doing anything

Read these in order at the start of every conversation:

1. `handoff.md`: the whole project from start to now: the goal, current state, files, rules, what failed and
   why, and **06 · Next step** (where to continue).
2. `AGENTS.md`: the rules for coding agents in this repository.
3. `CLAUDE.md`: what exists, conventions, run / test commands. Despite its name, it is the project guide for
   every agent.
4. `IMPLEMENTATION_PLAN.md`: every phase built so far (0–58c, 59a–59d, M1 ANC OPD), how a new phase is written up, and at the end the
   **Future development plan** (decisions the hospital owns, planned phases 49–57, national platforms, follow-ups,
   roadmap modules, recommended order). The next step is in `handoff.md` → 06.

Look things up in these as needed:
- `API.md`: every route. A test checks that it lists every route exactly.
- `DATABASE.md`: every table.
- `DESIGN.md`: UI rules.
- `ARCHITECTURE.md`: structure, security and deployment.
- `TESTING.md`: test strategy.
- `README.md`: features for users.
- `vision.md`: full Saudi-aligned enterprise HIS module catalogue (target blueprint).
- `Daily Development/Daily Update.md`: the daily log (one heading per day). Keep it and update it together with the
  other documents at each phase / push (user, 15 Dec): the day's work, commits and decisions.

## Working rules (short version; the documents above win)

- Work in phases:
  1. Implement.
  2. Write tests (`tests/test_app.py`).
  3. Check the UI on a throwaway database, never `instance/hms.sqlite`.
  4. Update `API.md`, `DATABASE.md`, `CLAUDE.md`, `README.md`, `IMPLEMENTATION_PLAN.md` and `handoff.md`
     (sections 02 and 06).
  5. Run the full suite.
  6. Commit and push.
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
- Tests: `.venv/Scripts/python -m pytest -q`. There are 360; they take about 21 minutes, and all must pass. Testing rule
  (user, changed 20 Dec): for each part, the changed module's tests plus the app-wide checks (`-k "<module words> or i18n or arabic or every_route or route_catalogue or menu_action or inline_code or json_helpers or merge or privilege"`, about 3–4
  minutes) before its push; the full suite once before a group of parts is pushed or once a day.
- Arabic (phase 55b, every module except the IT pages): new UI text goes in `tr()` (JS `hmsT('…')`) with an Arabic
  entry in `hms/translations/ar.json` (`flask --app hms i18n-missing` must print nothing; form validation `errors.append("…")` / `problems.append("…")` texts are checked too); keep English output
  identical (plurals as two keys); a translated `<option>` needs `value="English"`; never compare against or post a
  `tr()` value; messages stay English in code and are translated when shown (`i18n.message`); new modules go in
  `i18n.MESSAGE_MODULES`. Data is stored in English; Arabic digits typed by users become 0-9.
- Windows sandbox gotchas: `rg` is unavailable in Windows PowerShell 5.1 (use `Select-String`); `git add` / `git commit` fail on `.git/index.lock` inside the sandbox and `git push` has no DNS, so run pytest sandboxed and re-run git write/push commands with `BypassSandbox: true` using the same `toolSummary`.
- Adding a `@json_endpoint` requires updating `test_json_helpers_answer_errors_with_json` in `tests/test_app.py`; `page.emulateMedia()` is unsupported by `webview_browser` (verify dark-mode tokens in `hms/static/style.css`).
- A test (`test_merge_covers_every_patient_column`) fails when a new table links to `patients` without being handled
  by the patient merge: add the column to `merge.MOVE` (or `NOT_MOVED`).
- Surgery is priced by the OT tariff engine (`ot_tariff.compute`), used for both the estimate and the final charge;
  surgery services can't be ordered as plain services. Read `CLAUDE.md` → Operation Theatre before changing OT
  billing.
- Dev server: `.venv/Scripts/python -m flask --app hms run --port 5001 --debug` (Claude's browser pane uses
  `.claude/launch.json` "hms": port 5000, no debug).
- Never put the admin password in chat or files. Never commit `instance/`.

## Before you start: things that differ from Claude Code

### Local files are not in GitHub

The dev database (`instance/hms.sqlite`), the uploads and logs (`instance/`) and the virtual environment
(`.venv`) exist only on the machine where the project was developed.

**Working in that same folder:** everything is already there.

**Working from a fresh clone:**

```
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt
.venv/Scripts/python -m flask --app hms init-db
```

- `init-db` creates the database and asks for the admin password (or reads `HMS_ADMIN_PASSWORD`). Let the user
  type it, and never write it into a file.
- Add sample data, if wanted, with `.venv/Scripts/python -m flask --app hms seed-demo`.
- The tests don't need the dev database; they build their own temporary one.

### The commit line

`CLAUDE.md` and `AGENTS.md` say commit messages end with
`Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

That line is for commits made by Claude. **Do not copy it.** Leave it out, or use your own tool's attribution if
the user asks for one. Everything else about commit messages still applies: a short summary line, a body
explaining what changed and why, and commit / push only as the user has asked (after each phase).

### Don't use two tools at once

Don't work on this folder with Antigravity and Claude Code at the same time. Both edit the same files, run
migrations on the same `instance/` database, and push to the same `main` branch, so their edits can conflict or
overwrite each other.

**Finish and commit (and push) in one tool before switching to the other.** When you switch:
1. Run `git status` and `git log -1` to see where things stand.
2. Read `handoff.md` again.
3. When you stop, update `handoff.md` (sections 02 and 06) so the next tool or session can continue.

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
