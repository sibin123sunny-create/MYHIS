# Ḥayāh — Architecture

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

How Ḥayāh is built and how it should grow. Product scope and module behaviour come from `CLAUDE.md`.
Visual and UX rules come from `DESIGN.md`. This document covers everything underneath them.

The guiding rule: **one deployable application, one database, server-rendered pages.** That is enough for a
single hospital on a LAN. Add a component only when a measured need appears, and only the step listed in §14.

**Direction (23 Dec 2026):** one hospital group with many facilities on one shared system and one PostgreSQL database
(`vision.md`, §14.3 below). The guiding rule stays; the database and the hosting change. Unless a section says *target*, this
document describes what runs **today**: one hospital on SQLite.

---

## 1. Context and constraints (today)

| Constraint | Consequence for the architecture |
|---|---|
| Deployed in one hospital, on a LAN server or one PC, often without reliable internet | Runs fully offline; no cloud services are required for any core workflow |
| Small IT team, maybe none on site | One process, one database file, one folder to back up; no containers or orchestration required |
| Clinical and financial data | Integrity first: transactions, foreign keys, soft delete, audit trail, snapshots of prices and names |
| Dozens of concurrent users (front office, nurses, doctors, lab, pharmacy, stores) | A single web process with a few threads is enough; writes are short |
| Many modules on a long roadmap (`CLAUDE.md`) | A modular monolith: one blueprint per area, clear module boundaries, shared engines |
| Regulated data (HIPAA / GDPR / Saudi PDPL style rules) | Least-privilege access per menu and action, audit of reads that matter (prints) and of every write |

---

## 2. Tech stack

### MVP (current)

| Layer | Choice | Why |
|---|---|---|
| Language | Python 3.12+ | Readable, well known, good standard library (sqlite3, csv, secrets, datetime) |
| Web framework | Flask 3 | Small, explicit, blueprints map directly to hospital areas; no ORM or plugin lock-in |
| Templates | Jinja2 (server-rendered HTML) | Fast pages on old PCs, works without a build step, simple to print |
| Front-end behaviour | Plain JavaScript files per feature in `hms/static/` | Only where the page needs it (pickers, prescribing checks, line editors); no framework, no bundler |
| Styling | One stylesheet (`style.css`) with the tokens of `DESIGN.md` | One place for the design system |
| Database | SQLite (WAL mode, foreign keys on) | Zero administration, one file, transactional, fast for this load |
| Password hashing, sessions | Werkzeug security + Flask signed session cookie | Already part of Flask; no extra dependency |
| Barcodes | In-house Code 128 SVG (`hms/barcode.py`) | Tiny, no library, prints sharply |
| Tests | pytest + Flask test client | One dependency, tests run against a temporary database |
| Production server | Waitress (Windows) or Gunicorn (Linux) behind a reverse proxy for TLS | Pure-Python, stable, no compilation |

**Runtime dependencies are Flask and its own dependencies only.** Any new dependency needs a written reason:
what it replaces, its licence and how it is maintained. Prefer the standard library.

**Optional: `psycopg` 3** (`requirements-postgres.txt`), needed only when `HMS_DATABASE_URL` names a PostgreSQL database. Python has no
PostgreSQL driver of its own; psycopg is the usual one, actively maintained, licence LGPL-3.0 (used unchanged as a library).
Connections are used again by our own small pool (`hms/pg/pool.py`, 57d-4a; at most `HMS_DATABASE_POOL`, default 8, wait unused per process):
`psycopg_pool` would be a further package with threads of its own for about 60 lines.

### Explicitly not used (and why)

- **SPA framework / bundler** — adds a build pipeline and a second application to maintain; server-rendered pages
  meet `DESIGN.md`.
- **ORM** — the schema is simple SQL; hand-written parameterised queries are easier to read and tune.
- **Microservices, message brokers, caches** — neither one hospital nor the planned group justifies them; the
  multi-facility target (§14.3) keeps the modular monolith.
- **Cloud-only services** — the system must work when the internet is down.

---

## 3. Application architecture

### 3.1 Shape: a modular monolith

```
Browser ──HTTP(S)──▶ Reverse proxy (TLS) ──▶ Flask app (one process, several threads)
                                                ├── Blueprints (one per area)     ← routes, forms, permissions
                                                ├── Engines (shared domain logic)  ← rules, state changes
                                                ├── dbapi.py (the only file that talks to SQLite) · db.py (connection, migrate, audit)
                                                └── SQLite file + uploads folder (instance/)
```

### 3.2 Layers inside the app

| Layer | Lives in | Responsibility | Must not |
|---|---|---|---|
| **Route (view)** | Blueprint functions in each module | Parse the request, check privileges, call an engine, choose template / redirect, flash | Hold business rules that another module also needs |
| **Engine** | Plain functions in engine modules: `inventory.py`, `diagnostics.py`, `orders.py`, `billing.py`, `ipd/__init__.py`, `blood_bank/__init__.py`, `cssd/__init__.py`, `allergies.py`, `interactions.py`, `critical.py`, `ews.py`, `order_sets.py`, `ot_tariff.py`, `recycle.py` | Domain rules and state transitions (post stock, place orders, authorise result, charge beds, check allergies, screen blood donors) | Read `request` or render templates; commit on behalf of the caller unless documented |
| **Data access** | SQL in engines and views via `get_db()` | Parameterised SQL, joins, aggregates | Build SQL from user input by string formatting |
| **Templates** | `hms/templates/<area>/` | Display only; macros in `_macros.html`, partials prefixed `_` | Run queries or decide permissions beyond `can()` |
| **Static JS** | `hms/static/<feature>.js` | Progressive enhancement: search-as-you-type, inline checks, line editors | Be the only place a rule is enforced |

### 3.3 Module boundaries

- One **blueprint per area**, registered in `create_app`. A module owns its tables (e.g. lab owns `lab_samples`).
- Cross-module work goes through the owning module's **engine functions**, not by writing another module's
  tables directly. Example: IPD posts orders through `orders.place` / `ipd.post_orders`; pharmacy issues stock
  through the inventory engine.
- **Menus and privileges** for every module are declared once in `hms/modules.py` (`MODULES`). A new module
  adds its entry there; nothing else hard-codes menus. Obstetrics (`hms/obstetrics.py`) owns `ob_pregnancies`
  and `ob_anc_visits` behind the `anc` menu (view / create / edit / print); patient look-ups go through the
  Patient Index, not through direct writes to `patients`.

### 3.4 Request lifecycle

1. `before_request`: load the signed-in user (`auth.load_user`), check the CSRF token on every POST.
2. View: `@requires(menu, action)` (or `require()` inside the view for conditional actions).
3. Engine call(s) inside one database transaction.
4. `audit()` for every write.
5. `commit()` once, at the end of the view; any exception rolls back (connection closed without commit).
6. Redirect after POST (PRG) with a flash message; GET renders a template.

---

## 4. Data flow

### 4.1 Core clinical-financial flow

```
Registration ─▶ Encounter (OP / ER / IP) ─▶ EMR (complaints, diagnoses, notes)
                                    │
                                    ├─▶ Orders (services) ─▶ Bill line (OP invoice / IP running account)
                                    │        └─▶ Diagnostics: collect ─▶ accept ─▶ result ─▶ authorise ─▶ Critical alert
                                    └─▶ Medications ─▶ Allergy + interaction checks ─▶ Pharmacy dispense
                                                                         └─▶ Inventory: batch FEFO issue ─▶ stock_moves
```

### 4.2 Supply flow

```
PR ─▶ approval ─▶ RFQ ─▶ PO ─▶ approval ─▶ GRN ─▶ approval ─▶ stock_batches + stock_moves ─▶ supplier invoice ─▶ payment
```

### 4.3 Finance and ledger flow (FA / GL, 21 Dec)

```
Bills, payments, advances, corporate receipts, bank deposits, card settlements, petty cash, supplier invoices,
stock moves, payroll, settlements
        │   (never a hook inside billing: a ledger problem must not block a cashier)
        ▼
gl_post.sweep (Finance → Ledger postings, and the hourly worker job gl_post)
        │   target entry per document − what is already posted = delta journal (re-run posts nothing);
        │   changed documents only (gl_doc_state fingerprints); errors → gl_exceptions, one savepoint per document
        ▼
gl_journals / gl_lines ─▶ trial balance, ledger, bank reconciliation ─▶ income statement, balance sheet, VAT return
```

### 4.4 HR flow (HR1–HR6, 21 Dec)

```
Positions + department budget (HR2) ─▶ requisition ─▶ candidates ─▶ interviews ─▶ offer ─▶ onboarding (HR3)
   ─▶ Personnel user + HR file + salary (HR1) ─▶ leave / appraisals / training (HR1, HR5) ─▶ monthly payroll + WPS (HR4)
   ─▶ separation, clearance, end-of-service settlement (HR6)
Every HR request goes through one approvals engine (hr.py: APPROVAL_FLOWS, line manager → HR → Finance, never your own).
```

### 4.5 Rules every flow follows

- **State machines are explicit.** Each document has a `status` column with allowed transitions enforced in its
  engine (e.g. an order with work in progress blocks bill cancellation).
- **Snapshots at save time.** Clinical and financial rows copy names, codes, prices and tax detail when saved;
  later master changes never rewrite history.
- **Ledgers, not overwrites.** Stock changes are rows in `stock_moves`; payments are rows; bed occupancy is
  `bed_stays`. Totals are derived or kept in step inside the same transaction.
- **Soft delete** through `recycle.py` for records entered in error; masters use an Active flag.
- **Derived views** (census, dashboards, worklists) are computed by query on demand; no copies to keep in sync.

---

## 5. Folder structure

```
/                         repository root
├── CLAUDE.md             product scope, conventions, what is built
├── DESIGN.md             visual and UX system
├── ARCHITECTURE.md       this document
├── README.md             install and run instructions for operators
├── requirements.txt      pinned runtime + test dependencies
├── hms/                  the application package
│   ├── __init__.py       create_app: config, CSRF, Jinja helpers, blueprint registration, error pages
│   ├── dbapi.py          the database adapter: connect, savepoint, begin_write, errors, to_postgres (57d-1a)
│   ├── db.py             connection, schema migration, audit(), CLI commands (init-db, seed-demo)
│   ├── schema.sql        CREATE TABLE IF NOT EXISTS for every table
│   ├── pg/               PostgreSQL connection (57d-1b), tables (generated), functions, triggers, upgrades (57d-2); data copy and backup in `data.py`
│   ├── modules.py        MODULES registry: menus, actions, endpoints; requires / require / can
│   ├── auth.py           login, logout, account, session user
│   ├── <area>.py         one module per area (patients, encounters, emr, lab, pharmacy, ipd, purchase, obstetrics, …)
│   ├── <engine>.py       shared domain engines (inventory, diagnostics, orders, billing, recycle, …)
│   ├── static/           style.css + one JS file per interactive feature
│   └── templates/
│       ├── base.html, print_base.html, _macros.html, error.html
│       └── <area>/       templates per area; partials start with "_"
├── tests/                pytest suite (test_app.py; split per area when it grows)
├── Daily Development/    daily development log
└── instance/             NOT in git: hms.sqlite, secret_key, uploads/, backups/
```

Rules:
- A module file over ~1,500 lines is split into a package keeping the same blueprint names, so URLs and
  privileges don't change. Examples: `hms/ipd/` (shared helpers and blueprints in `__init__.py`, page modules `setup.py`,
  `emr.py`, `adt_views.py`, `billing.py`, `housekeeping.py`, `transfers.py`, `summary.py`) and `hms/blood_bank/`
  (`__init__.py`, `masters.py`, `donors.py`, `collection.py`, `processing.py`, `units.py`, `lab_tests.py`, `requests.py`, `patient_lab.py`, `issue.py`, `transfusion.py`); `hms/cssd/` (`__init__.py`, `masters.py`, `process.py`, `qc.py`, `requests.py`, `loaners.py`, `quality.py`, `dashboard.py`). Finance files: `receipts.py`,
  `advances.py`, `corporate.py`, `cashier.py`, `bill_cancel.py`, `reconcile.py`, `pettycash.py`, `gl.py`, `gl_post.py`, `gl_reports.py`;
  HR files: `hr.py` (HR file, approvals engine, leave), `hr_plan.py`, `hr_recruit.py`, `hr_payroll.py`, `hr_perf.py`, `hr_exit.py`;
  lab quality control: `lab_qc.py` (templates in `templates/lab/`); dietary: `dietary.py` (blueprints `dietary`, `dietdoc`
  for doctors in the EMR, `dietmeal` for nurses / doctors: extra and companion meals, nurse diet orders); dialysis: `dialysis.py` (board, sessions, water QC), `dialysis_orders.py` (`dialysisdoc` – the nephrologist's order from the EMR – and the unit's new-orders queue, series booking, moves, missed report), `dialysis_billing.py` (session visit, insurer block approvals, kits, issue from the dialysis sub-store, Dialysis bill with sections); telemedicine / home care: `telemedicine.py` (sessions, payment-gated link), `rpm.py` (remote monitoring: enrolment, limits, alert queue, chart panel, header badge), `homecare.py` (enrolment, visits, route planner, visit bag, home medication reconciliation, deliveries); ambulance: `ambulance.py` (vehicle register, checklist master, readiness checks and print; templates in `templates/ambulance/`, no cross-module writes in AMB-1). `test_route_catalogue_in_api_md_matches_the_app` guards the URL map. (AMB-2 to AMB-7 planned, 22 Dec)
- `assets.py` / `assets_pm.py` (blueprint `assets`: register, acceptance, tags, contracts / PM, work orders, recalls, disposal, depreciation, reports), `helpdesk.py` (service desk for every user), `sw_licences.py` (licence register) – BIT-1 … BIT-7.
- `icu_bundles.py` (`icub` /icu/bundles: I3 bundles, sedation holds, monitor feed), `rad_safety.py` (`radx`
  /radiology/x: machine schedule, safety screening, dose, actionable findings – hooks in `imaging.step` and
  `diagnostics` authorisation), `onc_ext.py` (`oncx` /oncology/x: radiotherapy, tumour boards, survival),
  `governance.py` (`gov` /governance: PDPL breach register, hand hygiene, accreditation), `portal_extras.py` (`portalx`
  /portal/more and `prodoc` /emr/pro: discharge summaries, surveys, PROs).
- `facilities.py` (blueprint `fac` /facilities): HK-1 … HK-4 cleaning rounds, linen, healthcare waste, facility rounds / generator tests (work orders through `assets_pm`).
- `bi_builder.py` (blueprint `bi` /reports/bi): R-1 catalogue-only report builder, R-2 MOH monthly statistical return.
- `portal.py` (blueprints `portal` /portal, `portaladmin` /front-office/portal): patient portal with its own sign-in (P-1 … P-6).
- `frontdesk.py` (blueprint `fo` /front-office): FO-1 … FO-6 – doctor weekday sessions and blocks (the slot rule behind `appointments.free_slots`), waitlist, family links, VIP / confidential records with break-the-glass (`restricted_gate`), referral appointments, no-show block.
- Everything that varies per installation lives in `instance/` or environment variables, never in the package.

---

## 6. Database

### 6.1 Engine and settings

- SQLite, one file `instance/hms.sqlite`.
- On each connection: `PRAGMA foreign_keys = ON` and a 10-second busy timeout (`dbapi.connect`),
  so concurrent writers wait instead of failing. `migrate()` sets `journal_mode = WAL` (stored in the file;
  readers never block the writer). WAL keeps `hms.sqlite-wal` / `-shm` beside the database: back up with the
  SQLite backup API, never by copying the file while the app runs.
- One connection per request (`g.db`), closed at teardown.

### 6.2 Schema and migrations

- `schema.sql` holds `CREATE TABLE IF NOT EXISTS` for every table and is applied on every start.
- New columns go in `EXTRA_COLUMNS` in `db.py` (added with `ALTER TABLE` when missing).
- Structural changes SQLite can't alter (dropping NOT NULL, changing constraints) use the table-rebuild helper.
- Data upgrades and new-menu privilege grants run once, guarded by a `had_<thing>` check that looks at the data
  or schema before the change.
- Indexes on columns added via `EXTRA_COLUMNS` are created in `migrate()`, never in `schema.sql`.
- Migrations are idempotent: running `migrate()` twice changes nothing. Every migration is tested against a copy
  of an older database before release.

### 6.3 Query rules

- Always parameterised (`?`). Table or column names in dynamic SQL come only from code constants (allow-lists).
- Money is stored as integer minor units or as values rounded to 2 decimals at every write; never compare
  floating-point totals without rounding.
- Dates are ISO-8601 text (`YYYY-MM-DD`, `YYYY-MM-DD HH:MM:SS`) in local hospital time; one timezone per
  installation (configured), so date comparisons in SQL are string comparisons.
- Lists paginate with `LIMIT` and sort on indexed columns; worklists filter by status and date first.
- Multi-step changes (invoice + lines + stock moves) happen in one transaction; the view commits once.

### 6.4 Files

Uploads (photos, documents, report files) are saved under `instance/uploads/` with generated names; the database
stores the generated name, original name, type and size. Files are served only through a view that checks the
user's privilege on the owning record, never as public static files.

---

## 7. Authentication and authorisation

### 7.1 Authentication (MVP)

- Username + password; hashes with Werkzeug's PBKDF2 / scrypt default.
- Signed, HTTP-only, SameSite=Lax session cookie; `Secure` and named `__Host-hms_session` when `HMS_HTTPS=1` (set it
  whenever the app is served over HTTPS); 8-hour lifetime; session cleared and re-created on login (prevents fixation).
- Per-tab sign-in (21 Dec): each tab holds its own tab key (sessionStorage); a new, duplicated or pasted-address tab
  signs in again (`/login?tab=1`); forms and script calls without a valid tab key are refused by the server; the
  session cookie ends when the browser closes. It stops casual reuse of a signed-in browser; the page itself is sent
  before the script checks it, so it is not a barrier against someone who can read the raw response.
- Server-side session register (`user_sessions`, 21 Dec): each sign-in gets a random `sid` (in the cookie and the
  table); sign-out, the idle timeout and 8 hours after sign-in end the row, so a copied cookie stops working
  (OWASP ASVS 3.3.1). Unknown usernames still get a password-hash check (no enumeration by response time).
- Uploads go through `hms/uploads.py` (extension + magic bytes in, exact type and no-script CSP out); CSV exports
  through `security.csv_writer` (no spreadsheet formulas from data); outbound NPHIES addresses through
  `nphies.endpoint_problem` (https, no local / private hosts).
- Only active users with `can_login = 1` can sign in; deactivating a user ends their session on the next
  request.
- Generic error on failure ("Incorrect username or password"). Lockout (`auth.locked_minutes`, table
  `login_attempts`): 5 failures for a username since its last successful sign-in, or 20 from one address, within
  15 minutes lock sign-in until 15 minutes after the last failure (`LOGIN_MAX_FAILURES`, `LOGIN_MAX_IP_FAILURES`,
  `LOGIN_LOCK_MINUTES`). Unknown usernames lock the same way, so the message reveals nothing. Failed sign-ins are
  audited (`login_failed`); an administrator saving a new password lifts the lock; attempts are kept 30 days.
- Two-step sign-in (phase 46): TOTP codes from an authenticator app after the password (`auth.mfa`), optional or
  required for administrators / everyone (`compliance_settings.mfa_policy`); used codes are refused, failures count
  towards the lockout; an administrator resets a lost authenticator.
- Idle timeout: the session ends after `idle_minutes` (default 30) without activity; unattended pages reload and sign
  out; the absolute session limit stays 8 hours.
- Audit trail: HMAC-SHA256 hash chain over every row (who, what, record, time, address, detail), triggers refusing
  changes, record views logged; `flask --app hms verify-audit` / *Audit Trail → Verify chain* finds the first changed or
  removed row. Keep the printed last hash outside the database (removing the newest rows isn't visible otherwise).
- Password rules: minimum length 10, checked against the user's name; users change their own password under
  Account. The first administrator password is entered by the installer at `init-db`; it never appears in files
  or logs.

### 7.2 Authorisation

- **Per menu, per action** privileges (view, create, edit, delete, print, plus area-specific actions such as
  approve, authorise level 1–3, discharge, supervise) stored per user, declared in `MODULES`.
- Default deny: a global check requires a signed-in user for every endpoint except
  `modules.PUBLIC_ENDPOINTS` (login, static files, pending MFA step, language switch, and the token-gated public donor
  e-questionnaire), and a menu's view privilege for its pages.
- Every route is protected with `@requires(menu, action)` or `require()`; templates use `can()` only to hide
  buttons — hiding is never the protection.
- **Record-level rules** sit in engines: a doctor login sees only their own appointments; a closed visit is
  editable until 23:59 on its closing day; IP orders are blocked after the final bill.
- Administrators hold everything; only administrators manage administrators; user managers can grant only what
  they hold themselves.
- **Request hardening (21 Dec, OWASP ASVS / CSRF cheat sheet / API Security Top 10):** every POST needs the session's
  CSRF token and is refused when it comes from another site (`security.cross_site_problem`: `Sec-Fetch-Site`, else
  `Origin` vs host / `TRUSTED_ORIGINS`); every script (`@json_endpoint`) call needs the token in `X-CSRF-Token`
  (`static/api.js` `hmsHeaders()`), so an address opened directly is 403; script calls are rate limited per user and
  endpoint (`security.rate_limited`, `JSON_RATE_LIMIT` per minute, 429); no session token ever goes in a URL; the
  session cookie is `HttpOnly`, `SameSite=Lax`, and `Secure` + `__Host-` prefix with `HMS_HTTPS=1`.

### 7.3 Future

- QR enrolment and recovery codes for TOTP two-step sign-in (TOTP verification itself is built in phase 46).
- Single sign-on (LDAP / Active Directory) where the hospital has it, mapped to the same privilege model.
- Role templates (copy-from already exists) as named roles to simplify large user bases.

---

## 8. API architecture

### MVP

- **HTML first.** Pages are server-rendered forms with POST-redirect-GET.
- **Small JSON endpoints** only for in-page features: patient / item / service search, free appointment slots,
  allergy and interaction checks before save. They:
  - live in the owning blueprint, under the same privilege checks as the page that uses them;
  - accept GET for reads and POST (with `X-CSRF-Token`) for anything that changes data;
  - return `{"ok": false, "error": "..."}` with a 4xx status on failure;
  - never return more fields than the page needs (no full patient records for a search dropdown).

### Future: integration API

Needed only when other systems connect (LIS analysers, PACS, insurance, national platforms, mobile apps):
- A separate blueprint under `/api/v1/`, JSON, versioned in the URL.
- Machine authentication with per-client API keys (hashed in the database, scoped to specific endpoints,
  rotatable) — not user sessions or cookies.
- Healthcare standards at the edge: HL7 v2 messages for LIS / ADT feeds, FHIR R4 resources for national
  platforms and portals, DICOM links for PACS. Internal tables stay as they are; mapping code translates.
- Idempotency keys on create calls; every call audited with the client id.

---

## 9. External services

| Service | Phase | Approach |
|---|---|---|
| Printers (A4, wristband, labels) | MVP | Browser printing of print templates; physical sizes set in CSS; no print server |
| Email / SMS / WhatsApp reminders | Future | One `notify` module with a provider adapter; outgoing messages queued in a table and sent by a background job, so a provider outage never blocks a user action |
| PACS / DICOM viewer | Built (link) / Future (DICOM) | Store accession numbers and open the vendor's viewer URL (`diag_settings`); full DICOM integration is future |
| LIS analysers (inbound ORU) | Future | HL7 v2 over MLLP via a small interface listener writing to the same result tables (outbound `ORM^O01` built in 57c) |
| Integration engine (e.g. Mirth) – outbound HL7 v2 | Built (phase 57c) | `hl7.py`: ADT A28 / A31 / A04 / A01 / A02 / A03 / A11 and ORM^O01 queued in `hl7_messages` at the event (never raises), sent by the job worker over MLLP with ACKs, in order per channel, backoff; channels from `HMS_HL7_CHANNELS` |
| Off-site backup storage (NAS / SAN folder, S3-compatible cloud) | Built (phase 57b) | `offsite.py`: verified folder copies and S3 PUT with stdlib SigV4; uncopied bundles are never pruned; targets only from the environment, never a web page |
| Payment gateway | Future | Hosted payment page; only gateway reference ids stored, never card data |
| Insurance / NPHIES / national platforms | Built (phases 50–51, `MockTransport` + `HttpTransport` awaiting CHI onboarding) | FHIR R4 client in `nphies_fhir.py` + `nphies.py`, with request / response logs (`nphies_messages`) |
| ZATCA Fatoora (e-invoice clearance / reporting) | Partly: invoices generated (phase 48); stamp and API in phase 49 | Signed XML sent per invoice; status and retries per invoice; billing keeps working when Fatoora is down |

Rule: every external call has a timeout, retries with backoff only for idempotent calls, and a visible status
(sent / failed / pending) in the UI. The hospital keeps working when any external service is down.

---

## 10. AI architecture

**Not required for the MVP.** Clinical decision support (allergy, interaction, duplicate therapy, critical
values) is rule-based and must stay deterministic and explainable.

If AI features are added later (e.g. drafting a discharge summary from the chart, suggesting ICD-10 codes from
notes):
- An optional module, switched off by default, behind its own privilege.
- AI output is always a **draft** the clinician reviews and signs; it is never saved as final automatically and
  never changes orders, doses or results.
- Send the minimum data needed, de-identified where possible, only to a provider covered by a data-processing
  agreement and allowed by local law; or use a model hosted on-premises.
- Log the prompt template version, the user who accepted the draft and what they changed; audit every use.
- The rest of the system must work identically with the module disabled.

---

## 11. Configuration and environments

| Setting | Source | Default |
|---|---|---|
| `HMS_SECRET_KEY` | Environment | Generated once into `instance/secret_key` |
| Database path | App config / environment | `instance/hms.sqlite` |
| Upload folder and size limits | App config | `instance/uploads/`, 5 MB (32 MB for ICD-10 import, 64 MB for code-set imports) |
| Session lifetime | App config | 8 hours |
| Hospital name, address, logo, timezone, MRN format | Database (Settings) | Set in Master → Settings |
| Feature switches (e.g. authorisation levels per section) | Database settings tables | Per module defaults |
| `HMS_DR_DIR`, `HMS_DR_INTERVAL_HOURS` | Environment | `instance/dr-bundles`, 1 hour (recovery bundles, phase 57a) |
| `HMS_BACKUP_FOLDERS` (`;`-separated), `HMS_BACKUP_S3_*` (bucket, endpoint, region, keys, prefix, lock days) | Environment | none (no off-site copy) |
| `HMS_MULTI_FACILITY` | Environment | off; `yes` allows a second facility (PostgreSQL only, E2) |
| `HMS_HL7_CHANNELS` (JSON), `HMS_HL7_FACILITY` | Environment | none (HL7 off) |
| User language (`users.language`, English / Arabic) | Database | English |

Environments:
- **Development:** `flask --app hms run --debug`, local `instance/`.
- **Test:** pytest creates a temporary database per test, `init_db` + seed data, CSRF enabled (tokens submitted by tests; disabled only in the anonymous-access sweep test).
- **Training / staging:** a copy of the application with its own `instance/` and demo data; never shares a
  database with production.
- **Production:** debug off, HTTPS, Waitress / Gunicorn, secret key from the environment.

Secrets never go in git, logs, chat or the database dump shared for support.

---

## 11a. Language, recovery and background jobs (phases 55–57)

- **Language (`i18n.py`, no library):** catalogue `hms/translations/ar.json` keyed by the English text; `tr()` in
  templates, `hmsT()` in scripts, `bi()` for bilingual patient prints. Messages stay English in the code and are
  translated when shown (`i18n.message`, with pattern keys for values). Data is stored in English (dropdowns submit
  English values); Arabic digits typed by users become 0-9 at the request (`i18n.request_class`). Coverage tests
  require Arabic for every text the app shows, except the IT pages: `tr()` / `bi()` literals in templates, messages
  (`flash`, `RuleError`, `abort`, `json_error`, validation lists `errors` / `problems` / `warnings` / `issues` / `out`,
  returns of `*_problem(s)` / `*_error` / `check_value`), and screen texts held in constants
  (`screen_value_texts()`, `variable_texts()`). A message holding another message is translated one level deep.
- **Disaster recovery (`dr.py`):** the main server writes recovery bundles (code, database copy, uploads, key,
  SHA-256 manifest); the standby **pulls** and verifies them (it is never written to by the main server), keeps
  generations and restores the newest good one into a runnable folder.
- **Job worker (`jobs.py`, `flask --app hms worker`):** one process runs scheduled jobs (`scheduled_jobs` with a lease,
  `job_runs`, heartbeat): recovery bundle + off-site copy, downtime sheet, HL7 sending. The web app never waits on it.
- **Several facilities (E2, `sites.py`, `facility_map.py`):** scoping sits in one place, the database: a connection starts blind and is told at the start of a request which facility it
  works for (server-side session record). Views and engines contain no facility filter. Wider reading is an explicit block (`sites.everywhere`: one patient's record or a safety check);
  work for the whole group is a listed page (`sites.WHOLE_GROUP`), a job or a command. A form carries the facility it was opened at; after a switch it is refused (409).
- **PostgreSQL (57d):** decided on 23 Dec 2026 as the database of the multi-facility target (stage E1 in `vision.md`); adapter
  built on SQLite (57d-1a), SQL port (57d-3), schema (57d-2) and connection (57d-1b) built; backup, restore and data copy built (57d-5, 57d-6); real use needs `HMS_POSTGRES_LIVE=yes` and the hosting. Until the move, SQLite with WAL plus the recovery bundles stays in use. Plan: `IMPLEMENTATION_PLAN.md` → *Phase 57d*.

## 12. Error handling and logging

- **User-facing errors** follow `DESIGN.md` §10: validation errors re-render the form with values kept;
  business-rule refusals flash a sentence explaining why and what to do; 400 / 403 / 404 / 500 use `error.html`.
- **Engines raise** `errors.RuleError("why, and what to do", back=url)` for rule violations; the app-wide handler
  rolls back, flashes the message and redirects to `back` (else the form's back / next field, else the referring
  page); for `@json_endpoint` views it answers 409 JSON. Views may still catch it to re-render a form. Older
  engines that return None / False on refusal adopt it as they are touched (first: purchase-return approval).
  Unexpected exceptions roll back the transaction and show the generic 500 page (500 JSON for script helpers).
- **No partial writes:** because the view commits once, an exception anywhere leaves the database unchanged.
- **Logging:** warnings and errors with stack traces go to `instance/logs/hms.log` (2 MB × 5 files, `LOG_DIR`
  to change; off in tests unless `LOG_DIR` is set), each line tagged with method, path and user id. Later: slow
  requests and external call failures. No patient data or passwords in log messages; use record ids.
- **Audit trail** (`audit()`, table `audit_log`) is separate from technical logs: who, what action, which entity,
  when — for every write, login and print. It is append-only for the application and kept per the hospital's
  retention policy.

---

## 13. Security boundaries

| Boundary | Control |
|---|---|
| Network | Served on the hospital LAN; remote access only through VPN or a reverse proxy with TLS; database file never exposed |
| Transport | HTTPS in production (TLS at the reverse proxy), HSTS, Secure cookies |
| Session | Signed cookie, HTTP-only, SameSite=Lax, 8-hour expiry, cleared on logout and login |
| Requests | CSRF token on every POST (form field `_csrf` or `X-CSRF-Token` header); POST for every change; open-redirect check on `next` |
| Authorisation | Server-side `requires` / `require` on every route and JSON endpoint; record-level rules in engines |
| Input | Parameterised SQL; Jinja auto-escaping (no `|safe` on user content); upload type and size checks; generated file names |
| Output | Security headers on every response: `Content-Security-Policy` (`default-src 'self'`, `script-src 'self'` with all JavaScript in `static/*.js` and no inline scripts or `on*` handlers; `style-src` still allows `'unsafe-inline'`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`, `Cache-Control: no-store` on HTML pages, HSTS when `HMS_HTTPS=1` |
| Data at rest | Server disk encryption (BitLocker / LUKS); encrypted, access-controlled backups |
| Accountability | Audit log of writes, logins and prints; soft delete with who / when; snapshots of clinical and financial values |
| Privacy | Minimum necessary data per screen and per endpoint; no patient data in URLs beyond ids; no personal data in logs |
| Anonymous incident reports | No reporter, user or address stored with the report or its audit row (`audit(..., anonymous=True)`); the report and audit times are exact and the web server / proxy access log still records the request, so the screen promises only that name and address are not stored |

---

## 14. Testing and deployment

### 14.1 Testing

- **Integration tests through the Flask test client** are the main safety net: each feature has a test that walks
  its real workflow (e.g. admission → arrival → orders executed → lab collection list) on a temporary database.
- **Unit tests** for pure engines with tricky rules: bed charges, census, tax calculation, FEFO issue, barcode
  encoding, interaction matching.
- **Migration tests:** build an old-shape database, run `migrate()`, check data and privileges.
- **Permission tests:** a user without the privilege gets 403 on the route and does not see the button.
- **UI check** before merging visible changes: a throwaway instance with demo data, checked in the browser in
  light / dark, at 860px and in print preview.
- The full suite runs before every push and must pass.

### 14.2 Deployment (MVP)

- One server (Windows or Linux) on the hospital LAN: Python virtual environment, Waitress / Gunicorn as a service,
  reverse proxy (IIS, Caddy or nginx) for TLS.
- **Release:** stop service → back up `instance/` → update code (git tag) → install pinned requirements → start
  service (migrations run automatically) → smoke-test login and one workflow.
- **Rollback:** restore the previous code tag and the `instance/` backup taken just before the release.
- **Backups:** `flask --app hms backup-db --to <folder>` (online backup + integrity check + uploads, keeps the
  newest 14) nightly via Task Scheduler / cron and before each release; copied off the server, encrypted;
  restore tested monthly. Steps in `README.md`.

### 14.3 Multi-facility target and scaling path

**Decision (23 Dec 2026):** all facilities of one hospital group share **one application and one PostgreSQL database**. This
replaces the earlier position (*one installation per hospital first*). Unrelated hospitals are not mixed in one database: each
gets its own installation. Nothing below is built yet; the stages are those of `vision.md` §6.

| Topic | Today | Target |
|---|---|---|
| Database | SQLite, one file | PostgreSQL with a streaming standby and automatic switch-over (57d, E1) |
| Application | One process, several threads | The same monolith, several processes on two or more servers behind the proxy (E1) |
| Facility | Not modelled | Group → legal entity → facility; facility-owned rows carry `facility_id`, shared rows don't (E2) |
| Patient | `patients.mrn` unique | One enterprise identity with linked facility MRNs (E2) |
| Privileges | `user_privileges` (user, menu, action) | The same, per facility; checked on the server for every route and record (E2) |
| Numbers and names | Unique in the whole system | Unique per facility or legal entity (E2) |
| Settings | One row (`nphies_settings`, `einvoice_settings`, `bb_settings`, …) | One row per facility or legal entity, with group defaults (E2) |
| Uploads | Local folder | Storage shared by every application server, copied to the second site (E1) |
| Sign-in | Password and two-step sign-in | Single sign-on added (E2) |
| Network loss | Works on the hospital LAN | Two independent links per site; downtime summary and paper forms at each facility; back-entry (E2) |
| Hosting | One server on the LAN | Two data centres in the Kingdom (E1) |

**Rules for the target**

1. Facility scoping is applied in one place in the data layer, not repeated by hand in each view. A test checks that every
   facility-owned table is scoped.
2. Before adding `facility_id`, each table is classified as *shared*, *facility-owned* or *default with override*
   (`vision.md` §3.2) and recorded in `DATABASE.md`.
3. A shared record seen from another facility follows the cross-facility access rules and is audited.
4. State kept in one process must move to the database before a second process runs: the JSON rate limit
   (`app.extensions["hms_rate"]`) is one.
5. The audit chain writes one row after another. Load-test it early, because every facility will write to it.

**Other scaling steps (only when measured)**

| Signal | Step |
|---|---|
| Slow reports blocking clinical screens | Run heavy reports from a read replica / nightly reporting copy |
| Background work grows | More workers on the jobs table (`SELECT … FOR UPDATE SKIP LOCKED` on PostgreSQL) — no message broker |
| One database can't hold the group's load | Tune, then partition the largest tables; no split per facility without a new decision |

Not on the path: microservices, Kubernetes, event buses. Each would cost more in operation than it would save.

---

## 15. MVP vs future summary

| Area | MVP (now) | Future (when needed) |
|---|---|---|
| App | Flask modular monolith, server-rendered | Same; split large modules into packages |
| Database | SQLite WAL, one file | PostgreSQL (decided 23 Dec 2026, §14.3) |
| Facilities | One hospital | Many facilities of one group in one system (§14.3) |
| Auth | Password + session, per-menu / action privileges, lockout, optional / required TOTP two-step sign-in, idle timeout, hash-chained audit trail | QR enrolment and recovery codes, LDAP / SSO, named roles |
| API | Internal JSON for page features | Versioned `/api/v1/`, HL7 v2, FHIR, API keys |
| Integrations | Browser printing; ZATCA invoice XML / QR data generated (no Fatoora call yet); NPHIES FHIR R4 client built (`MockTransport` active, CHI HTTP ready); outbound HL7 v2 MLLP built | ZATCA stamp + Fatoora, live CHI NPHIES onboarding, SMS / email, PACS DICOM, inbound LIS ORU, payment gateway, national platforms (plan phase 49) |
| AI | None (rule-based decision support) | Optional draft-only assistants with audit |
| Ops | Single server with recovery bundles, standby pull/verify/restore, and `flask worker` off-site NAS/SAN/S3 backups | Multiple processes, reporting copy |
