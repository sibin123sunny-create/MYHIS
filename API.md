# Ḥayāh — API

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

How Ḥayāh talks to browsers and to other systems. Source of truth: `CLAUDE.md` (scope),
`ARCHITECTURE.md` (layers, security, environments) and `DATABASE.md` (data, ownership, privacy). The route
catalogue in §15 is generated from the application's URL map, so it lists every endpoint that exists today.

**Principle:** the product is a server-rendered web application. Its "API" today is HTML pages and form
posts, plus eleven small JSON endpoints that make pages interactive. A machine-facing API for external systems
is defined here (§8) but is built only when the first integration needs it.

---

## 1. Interfaces at a glance

| Interface | Consumers | Format | Status |
|---|---|---|---|
| Pages and forms | Staff browsers | HTML (GET), form POST → redirect | Built (761 routes, §15) |
| Page-helper JSON | The application's own JavaScript | JSON (GET / POST) | Built (11 `@json_endpoint` helpers, §5) |
| Protected files | Staff browsers | Image / PDF / XML / JSON / snapshot download | Built (§6) |
| Print views | Staff browsers | HTML sized for A4 / wristband / label | Built |
| Integration API `/api/v1/` | LIS, PACS, portal / mobile | JSON, HL7 v2, FHIR R4 | Future (§8) |
| Outbound integrations | HL7 v2 MLLP, NPHIES FHIR R4, PACS viewer; SMS / payment | Provider APIs & transport outboxes | Partial (HL7 v2 / NPHIES / PACS built; SMS / payment future, §9) |
| Inbound webhooks | Payment gateway, SMS delivery receipts | JSON + signature | Future (§10) |

---

## 2. Conventions for all internal endpoints

| Topic | Rule |
|---|---|
| Base | Same origin as the pages, e.g. `https://his.hospital.local/` (no CORS; cross-origin calls are refused by the CSP `connect-src 'self'`) |
| Paths | `/<area>/<resource>[/<id>][/<action>]`, lower-case, hyphenated (`/adt/admission/12/transfer`). Ids are integer primary keys; never names, MRNs or other personal data in paths or query strings |
| Methods | GET reads and never changes data. POST performs every change (create, edit, cancel, approve, delete). No PUT / PATCH / DELETE: HTML forms can't send them and one verb keeps CSRF handling uniform |
| After a POST | Redirect (303 / 302) to the page that shows the result, with a flash message (post-redirect-get). On validation errors the form is re-rendered with the entered values and status 200 |
| Character set | UTF-8 everywhere (Arabic names included) |
| Dates | `YYYY-MM-DD`; date-times `YYYY-MM-DD HH:MM[:SS]` in hospital local time |
| Money | Numbers with up to 2 decimals; currency is the installation's single currency |
| Booleans in forms | Checkbox present = true, absent = false |
| Lists of values in forms | Repeated field names (`order_id=3&order_id=7`) |

---

## 3. Authentication

| Item | Rule |
|---|---|
| Method | Username + password on `/login`; a signed, HTTP-only, SameSite=Lax session cookie identifies the user afterwards (`Secure` and HSTS with `HMS_HTTPS=1`) |
| Session | 8 hours; ends on `/logout` (POST), on deactivation of the user or of `can_login`, or on expiry |
| Default deny | Every endpoint outside `modules.PUBLIC_ENDPOINTS` (`/login`, `/login/verify`, `/language`, `/blood-bank/eq/<token>`, and `/static/…`) requires a signed-in user; anonymous requests are redirected to `/login?next=<path>` (only local paths are honoured for `next`, while invalid `/blood-bank/eq/<token>` tokens return 404) |
| Fail closed | A signed-in request is allowed only for a shared lookup (`SHARED_ENDPOINTS`), a signed-in page (`SIGNED_IN_ENDPOINTS`: account, logout, dashboard), a view that checks the record itself (`SELF_CHECKED_ENDPOINTS`), or a menu's endpoint when the user has that menu's view privilege; any other endpoint → 403, also for admin |
| CSRF | Every POST carries the session's token: form field `_csrf`, or header `X-CSRF-Token` for script calls. Missing / wrong token → 400 |
| Lockout | 5 failed sign-ins per username (since its last success) or 20 per address within 15 minutes lock sign-in for 15 minutes after the last failure; the message is the same for unknown usernames |
| Future (machines) | API keys for `/api/v1/` (§8.2); never session cookies |
| MFA (people) | Built: TOTP second factor (`/login/verify`, `/account/two-step`), configurable policy (`Off` / `Administrators` / `Everyone`) |
| Future (people) | LDAP / SSO mapped to the same privileges |

---

## 4. Authorisation

All checks run on the server; the browser only hides buttons the user can't use.

1. **Menu check (global, before every request):** an endpoint that belongs to a menu (by endpoint or blueprint in
   `MODULES`) needs that menu's `view` privilege → otherwise 403.
2. **Action check (per route):** `@requires(menu, action)` or `require(menu, action)` inside the view for
   `create`, `edit`, `delete`, `print`, `cancel`, `approve`, `authorise level 1–3`, `discharge`, `supervise`,
   `confidential`, … → 403.
3. **Record rules (in engines):** a doctor login sees only their own appointments and critical alerts; closed
   visits are read-only after their closing day; the IP account takes no lines after the final bill;
   confidential note headings need `confidential`; files are served only to users who may see the owning record.
4. **JSON endpoints and files** use exactly the same checks as the page that calls them.

Status codes: 302 → `/login` (not signed in), 403 (signed in, not allowed), 404 (record doesn't exist or is
soft-deleted). A 403 never reveals whether the record exists. Every POST that changes data writes an
`audit_log` row; prints are audited too.

Two automated tests guard this: every route redirects anonymous users to `/login`, and a signed-in user with no
privileges reaches nothing but the home page.

---

## 5. Page-helper JSON endpoints

Called by the application's own scripts, same session and privileges as the page (`GET` helpers are read-only; `POST /nursing/mar/<aid>/scan-check` logs scan outcomes). Every call must send the login's CSRF token in the `X-CSRF-Token` header and this tab's key in `X-Tab-Token` (`static/api.js` `hmsHeaders()`, per-tab sign-in); without it the answer is `403` JSON, so an address opened directly in the browser is refused. Responses are `Cache-Control: no-store`.

| Method + path | Used by | Access | Query parameters | Response |
|---|---|---|---|---|
| `GET /appointments/slots` | Booking form | Appointments menu | `doctor_id`, `date` | `["09:00", "09:15", …]` free slots – from the doctor's weekday sessions (FO-1) or daily hours, minus booked, blocked (leave / closures, FO-2) and past slots |
| `GET /appointments/patient-search`, `GET /encounters/patient-search` | Booking, registration | Appointments / Encounters menu | `q` (≥ 2 chars: name, Arabic name, MRN, phone) | `[{id, mrn, name, phone}]`, max 10 |
| `GET /emr/drugs/search` | Prescribing picker | `emr_patients:view` | `q` (generic or brand) | `{results: [{id, name, drug_class} or {id, name, brand, dose_label, dose_id, item_id}]}`, max 20 |
| `GET /emr/drugs/generic/<gid>` | Prescribing picker | `emr_patients:view` | — | `{id, name, drug_class, doses: [{id, label, route, dose, frequency, duration, brands: [{id, name, manufacturer, pack, price}]}]}` |
| `GET /emr/allergies/patient/<pid>/check` | Prescribing, before save | `emr_patients:view` + chart access | `generic_id` or `drug` (free text) | `{matches: ["Penicillin (drug class): Rash (Moderate)"], alerts: [{kind: "Interaction" / "Duplicate", severity, with, text, advice, reason}]}` |
| `GET /emr/icd10` | Diagnosis picker | `emr_patients:view` | `q` (empty = user's most used) | `{frequent: bool, results: [{id, code, description}]}` |
| `GET /emr/orders/services` | Order picker | `emr_patients:view` | `q`, `category_id` | `{results: [{id, code, name, category, subcategory, department, price, instructions}]}` |
| `GET /inventory/api/items` | Purchase / stock / pharmacy / patient indent line editors | Any inventory menu, a pharmacy panel or Patient Indent | `q`, `store_id`, `vendor_id` | `{results: [{id, code, name, …, stock, rate, discount_pct, sale}]}` |
| `POST /nursing/mar/<aid>/scan-check` | Barcode MAR scanner (`mar_scan.js`) | `nursing_mar:create` + admission access (`X-CSRF-Token`) | `patient`, `item` (JSON body: MRN/wristband or drug/batch barcode) | `{ok, patient_ok, item_ok, …}` five-rights match details |

Also HTML fragments for in-page loading: `GET /emr/encounter/<eid>/note-form` (a template's form, inline in
the consultation step).

Rules for these endpoints:
- Return only the fields the picker shows; results are capped (10–20 rows) and require a minimum query length
  where the data is personal (patient search).
- Errors: every helper is marked `@json_endpoint` (`hms/errors.py`) and answers errors as
  `{"ok": false, "error": "<message for the user>"}` with the status (401 signed out, 403, 404, 409, 500), never
  an HTML page or a sign-in redirect. Scripts call them through `hmsJSON(url)` (`static/api.js`), which rejects
  with that message, and show it in the picker with `hmsShowError(el, err)`. The note-form fragment
  (`emr.note_form`) follows the same rule. The `error` text is in the user's language (phase 55b: `json_error`
  passes it through `i18n.message`); flash messages are translated the same way when the page shows them. Every
  form, query and JSON value arrives with Western digits (Arabic-Indic digits converted; password fields as typed).
- The server repeats every check on save (allergy, interaction, stock, price); the JSON answer only warns early.

---

## 6. Files and print views

| Endpoint | Content | Access |
|---|---|---|
| `GET /patients/<pid>/photo`, `GET /emr/patient/<pid>/photo` | Patient photo | Patient / chart view privilege |

All uploaded files are accepted only when the extension and the file's first bytes agree (`uploads.check`: JPG / PNG / WEBP / PDF, plus DOC / DOCX for vendor contracts) and served by `uploads.send` with the exact content type, `nosniff` and a content policy that runs no script; any other stored kind is `404`.

| `GET /emr/report/<rid>/file` | Uploaded clinical report | `emr_patients:view` |
| `GET /diagnostics/file/<fid>` | Result image / report file | Section staff, or the doctor once the result is authorised |
| `GET /dental/image/<iid>` | Dental image / X-ray | `emr_patients:view` |
| `GET /ivf/consents/<xid>/file` | Signed IVF consent scan | `ivf_cycles:view` or `ivf_donors:view` (by owner) |
| `GET /vendors/contract-file/<cid>` | Vendor contract | Vendors menu |
| `GET /master/deleted/photo/<row_id>` | Removed patient photo (restore preview) | Deleted Records menu |

Also downloadable generated documents: ZATCA invoice XML (`GET /billing/einvoice/<eid>.xml`), NPHIES FHIR JSON (`GET /insurance/nphies/<mid>/json`), PDPL patient export JSON (`GET /privacy/patient/<pid>/export`), Downtime HTML snapshot (`GET /downtime/snapshot`), and CSV exports (`lab.rejections`, `cssddash.report`, `reports/*`).

- Files are stored under `instance/uploads/` with generated names and served only through these views (never
  as static files), with `nosniff`. Uploads accept only listed types (JPG, PNG, WebP, PDF) and sizes (5 MB;
  32 MB for the ICD-10 import, 64 MB for code-set imports); oversized → 413 page.
- Print views (admission slip, wristband, requisition, prescription, invoice, lab / imaging report, census)
  are GET pages that need the menu's `print` action where defined; each print is audited.

---

## 7. Validation and error conventions

| Situation | Pages / forms | JSON (`@json_endpoint` views) |
|---|---|---|
| Field invalid or missing | 200, form re-rendered with values kept, one flash per problem ("Enter a quantity greater than 0") | 400 `{"ok": false, "error", "fields": {"qty": "…"}}` |
| Business rule refuses the action | `raise RuleError("why, and what to do")` → rolled back, error flash, redirect back (or explain inline) | 409 `{"ok": false, "error"}` |
| Bad or missing CSRF token | 400 page "Reload the page and try again" | 400 |
| Not signed in | 302 → `/login?next=…` | 401 `{"ok": false, "error": "You have been signed out. …"}` |
| Not allowed | 403 page | 403 |
| Not found / deleted | 404 page | 404 |
| Upload too large | 413 page | 413 |
| The system is busy (another save held the lock over 10 s, or two saves waited for each other) | 503 page "your last step was not saved", `Retry-After: 5`; never repeated automatically | 503 `{"ok": false, "error"}` |
| Server error | 500 page "Nothing was saved"; full traceback in `instance/logs/hms.log` only | 500 `{"ok": false, "error": "Server error"}` |

- Validation happens on the server for every field (type, length, allowed value from the lookup / master,
  date order, quantities > 0, stock available, status allows the action). Client-side checks only add speed.
- One request = one transaction: on any error nothing is saved.
- Messages are written for staff, never contain stack traces, SQL or other patients' data.

---

## 8. Integration API (future, `/api/v1/`)

Built only when a real integration starts; until then no machine endpoints exist.

### 8.1 Shape

- Blueprint under `/api/v1/`, JSON (`application/json; charset=utf-8`), versioned in the path; breaking changes
  get `/api/v2/`.
- Healthcare standards at the edge, mapped to the existing tables by translation code:
  - **HL7 v2 over MLLP** (separate listener process) for LIS analysers (ORM out, ORU in) and ADT feeds (A01 /
    A02 / A03).
  - **FHIR R4 REST** for national platforms, insurance (NPHIES) and a patient portal: `Patient`, `Encounter`,
    `ServiceRequest`, `Observation`, `DiagnosticReport`, `MedicationRequest`, `AllergyIntolerance`, `Coverage`.
  - **DICOM** stays with the PACS; Ḥayāh stores accession numbers and viewer links only.

### 8.2 Authentication and authorisation

- Per-client API keys: random 32-byte secrets shown once at creation, stored hashed, with a client name, scopes
  (e.g. `results:write`, `patients:read`), allowed source addresses, expiry and an active flag. Sent as
  `Authorization: Bearer <key>` over HTTPS only.
- Scopes are checked on every call like user privileges; a key never has administrator rights.
- Rotation: two active keys per client during a change-over; revoking takes effect immediately.

### 8.3 Requests and responses

- Success: `200` (read / update), `201` (created, with `Location`). Body = the resource.
- Errors: `{"error": {"code": "validation_failed", "message": "…", "details": [{"field": "…", "issue": "…"}]}}`
  (FHIR endpoints return an `OperationOutcome` instead).
- Creates accept an `Idempotency-Key` header; a repeated key returns the first result instead of creating twice.
- Every call is audited with the client id; request / response bodies of interface messages are kept in an
  interface log for troubleshooting (with the same retention and access rules as clinical data).

### 8.4 Pagination and filtering

- Cursor pagination for machine lists: `?limit=50&cursor=<opaque>` (max 200), response `{data: [...],
  next_cursor}`; ordered by `id`. Filters as query parameters (`updated_since`, `status`, `patient_id`).
- Pages for people keep page numbers (`?page=N`, 50 per page) on long masters (patients, ICD-10, services,
  items) and date / status filters on worklists (`date`, `from`, `to`, `status`, `station_id`, `store_id`, `q`).

---

## 9. External services (outbound)

| Service | Purpose | Phase | Approach |
|---|---|---|---|
| SMS / WhatsApp / email | Appointment reminders, results-ready notices | Future | `notify` module with one adapter per provider; messages written to an outbox table and sent by a worker; status Pending → Sent / Failed with retries |
| Payment gateway | Online / card payments | Future | Hosted payment page or terminal; Ḥayāh stores only the gateway's reference and amount — never card data |
| PACS viewer | Open images for an accession | Built (link) | `diag_settings` holds the viewer URL pattern; the browser opens it; no server-to-server call |
| LIS / ADT / RIS interfaces | Orders out, results & ADT feeds | Built (`hl7_messages`) | Outbound HL7 v2 MLLP outbox (`ADT^A28/A31/A04/A01/A02/A03/A11`, `ORM^O01`) with TCP sender (`HMS_HL7_CHANNELS`); inbound ORU future |
| Insurance / NPHIES | Eligibility, pre-authorisation, claims | Built (`nphies_messages`) | FHIR R4 `Bundle` builder + transport adapter (`MockTransport` / `HttpTransport`) |

Fault tolerance for every outbound call:
- Never inside the user's request when it can wait: write to the outbox in the same transaction, send from the
  worker. The user's action succeeds even if the provider is down.
- Timeouts (connect 5 s, read 15 s); retries with exponential backoff and jitter only for idempotent calls or
  with an idempotency key; give up after a set number of attempts and show the message as *Failed* with a
  *Retry* button.
- A circuit breaker per provider: after repeated failures, pause sending for a few minutes and alert an
  administrator.
- Provider credentials live only in server environment variables; the browser never calls providers directly.

---

## 10. Webhooks (inbound, future)

Only for providers that must call back (payment results, SMS delivery receipts).

| Rule | Detail |
|---|---|
| Endpoint | `POST /api/v1/webhooks/<provider>` — exempt from session and CSRF, nothing else |
| Verification | HMAC-SHA256 signature of the raw body with the provider's shared secret, compared in constant time; reject if the signed timestamp is older than 5 minutes (replay); optional source-address allow-list |
| Idempotency | Store each event id; a repeated event returns 200 without acting again |
| Processing | Validate, store the event, answer `200` within a second; apply it from the worker |
| Trust | A webhook only moves its own record forward (e.g. marks a payment *Confirmed* after re-checking the amount and reference); it never creates users, changes privileges or edits clinical data |
| Logging | Event id, provider, outcome; no card or personal data beyond the reference |

---

## 11. Rate limiting and abuse protection

| Target | Limit | Where |
|---|---|---|
| Sign-in | 5 failures / username, 20 / address, 15-minute lock | Application (built) |
| Search JSON endpoints | Minimum query length; results capped at 10–20 rows | Application (built) |
| Every JSON endpoint | 120 calls per user and endpoint per minute (`JSON_RATE_LIMIT`), `429` beyond | Application (built, 21 Dec) |
| Page and JSON requests per session | e.g. 300 / minute; 429 page beyond | Reverse proxy (add with HTTPS) |
| Integration API | Per API key, e.g. 60 requests / minute, burst 120; `429` with `Retry-After` | Application or proxy (future) |
| Webhooks | Per provider, e.g. 120 / minute | Proxy (future) |
| Uploads | 5 MB per file (32 MB ICD-10 import, 64 MB code-set imports) | Application (built) |

---

## 12. Configuration (environment variables)

Secrets are set on the server only: never in git, templates, JavaScript, URLs or logs.

| Variable | Needed | Purpose |
|---|---|---|
| `HMS_SECRET_KEY` | Production | Signs session cookies and CSRF tokens. If unset, a random key is created once in `instance/secret_key` |
| `HMS_ICU_DEVICE_KEYS` | When monitors are connected | Comma-separated keys (≥ 24 characters each) a monitor gateway sends as `X-Device-Key` to `POST /icu/bundles/feed`; config `ICU_DEVICE_KEYS`. No key = the feed refuses everything |
| `HMS_ADMIN_PASSWORD` | Optional, first install | Password for the initial `admin` login at `init-db`. If unset, `init-db` prompts interactively with hidden input; it is never printed or written to a file |
| `HMS_HTTPS` | Production behind HTTPS | `1` makes cookies Secure and adds HSTS |
| `HMS_PROXY_COUNT` | Behind reverse proxy | Number of trusted reverse proxies in front of WSGI (enables `ProxyFix` for client IP / scheme) |
| `HMS_TRUSTED_ORIGINS` | Optional | Extra addresses the HIS is reached under (comma-separated, e.g. `https://his.hospital.sa`): form posts whose `Origin` is not this host or one of these are refused |
| `HMS_HL7_CHANNELS` | Optional | HL7 v2 channels to the integration engine, JSON: `[{"name", "host", "port", "events": ["ADT", "ORM"], "receiving_app", "receiving_facility", "timeout"}]` |
| `HMS_HL7_FACILITY` | Optional | Sending facility in MSH-4 (default HAYAH) |
| `HMS_DR_DIR` | Optional | Recovery bundle folder (default `instance/dr-bundles`); share it read-only with the standby |
| `HMS_BACKUP_FOLDERS` | Optional | Off-site copies of recovery bundles: NAS / SAN folders separated by `;` |
| `HMS_BACKUP_S3_ENDPOINT`, `HMS_BACKUP_S3_BUCKET`, `HMS_BACKUP_S3_REGION`, `HMS_BACKUP_S3_ACCESS_KEY`, `HMS_BACKUP_S3_SECRET_KEY` | Optional | S3-compatible storage for off-site copies (a write-only key: PutObject, no delete / list). Optional `HMS_BACKUP_S3_PREFIX` (`hayah/`), `HMS_BACKUP_S3_SSE` (`AES256`), `HMS_BACKUP_S3_LOCK_MODE` + `HMS_BACKUP_S3_LOCK_DAYS` (Object Lock), `HMS_BACKUP_S3_ADDRESSING` (`path` / `virtual`) |
| `HMS_DR_INTERVAL_HOURS` | Optional | Target interval of recovery bundles (default 1): the Backup & Recovery page warns when the newest is older than twice this |
| *Future:* `HMS_SMS_PROVIDER`, `HMS_SMS_API_KEY`, `HMS_SMS_SENDER` | SMS / WhatsApp reminders | Provider choice and credentials |
| *Future:* `HMS_SMTP_HOST`, `HMS_SMTP_USER`, `HMS_SMTP_PASSWORD`, `HMS_MAIL_FROM` | Email | Outbound mail |
| *Future:* `HMS_PAYMENT_API_KEY`, `HMS_PAYMENT_WEBHOOK_SECRET` | Payment gateway | Server-side key and webhook signature secret |
| *Future:* `HMS_NPHIES_CLIENT_ID`, `HMS_NPHIES_CLIENT_SECRET`, `HMS_NPHIES_URL` | Insurance platform | OAuth client credentials and endpoint |

Non-secret settings (database path, upload folder and limits, log folder, lockout thresholds) are application
configuration (`ARCHITECTURE.md` §11); hospital details are edited in Master → Settings.

---

---

## 13. Data privacy

- **Minimum necessary:** each endpoint returns only what its screen needs; search results are capped; patient
  search needs at least 2 characters.
- **No personal data in URLs, logs or analytics:** ids only in paths; log lines carry method, path and user id.
- **No caching of patient pages:** HTML responses are `Cache-Control: no-store`.
- **Same rules for machines:** integration clients get scoped keys, see only their scopes, and every call is
  audited; outbound messages carry the minimum (e.g. an SMS says "your appointment tomorrow at 10:15", not the
  diagnosis).
- **Third parties:** a provider receives personal data only under a data-processing agreement and where local
  law (e.g. Saudi PDPL) allows; interface logs are protected like clinical records.

## 14. Failure handling (summary)

| Failure | Behaviour |
|---|---|
| Database busy | Writers wait up to 10 s (busy timeout); then a 500 page with nothing saved |
| Unexpected error | Transaction rolled back, 500 page, traceback in the log |
| Validation / rule | Form re-rendered or flash; nothing saved |
| Provider down (future) | Outbox keeps the message; retries with backoff; *Failed* status and manual retry; core work unaffected |
| Duplicate submission | Buttons disabled while posting; document numbers unique; idempotency keys on the integration API |
| Webhook replay or forgery | Rejected by timestamp, signature and event-id checks |

---

## 15. Route catalogue

Generated from the application's URL map. *Menu* is the menu whose `view` privilege the global check requires;
write actions additionally check their action privilege inside the route (§4). "Checked in the view" routes
serve several menus (e.g. notes for EMR and Nursing) and decide access from the record.

#### CSSD

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/cssd/` | `cssd.index` | cssd_process | Sterile Processing worklist by stage (`tab` dirty / washed / packed / loads / store / issued): receive, wash cycle, pack, start a load, issue to a location; expired packs banner. |
| POST | `/cssd/receive` | `cssd.receive` | cssd_process | Receive dirty sets (`edit`) under a receipt number (CSR…, `cssd_receipts` + lines): scanned `codes` (set barcode or pack number, duplicates ignored), `location_id` / department, note; an issued pack becomes Used (on its case's patient when issued for one). |
| POST | `/cssd/wash` | `cssd.wash` | cssd_process | Wash / ultrasonic cycle (`edit`): `machine_id`, `cycle_no`, `result` Pass / Fail, `copy_id[]` (Pass → Washed, the copy keeps the cycle as `last_wash_id`). |
| GET,POST | `/cssd/inspect/<int:cid>` | `cssd.inspect` | cssd_process | Inspect a washed set against its current composition version (`edit`): `found_<n>` / `damaged_<n>` per instrument, every inspection checklist item (`check[]`), note; shortfall → Discrepancy (the pack is labelled incomplete). |
| POST | `/cssd/pack/<int:cid>` | `cssd.pack` | cssd_process | Pack a washed, inspected set (`edit`): every packing checklist item (`check[]`), `checked_by` (second person), count from the inspection (version and checklist kept on the pack), `packaging_id`, `store_id`; the packaging item is taken from the CSSD sub-store. |
| POST | `/cssd/load` | `cssd.new_load` | cssd_process | Start a sterilization load (`edit`): sterilizer, program, cycle, `pack_id[]`, `bi_used` + `bi_lot` (required with implants; the BI item is taken from the CSSD sub-store). |
| GET | `/cssd/load/<int:lid>` | `cssd.load` | cssd_process | Load page: monitoring, BI, release, packs with the patients they were used on. |
| POST | `/cssd/load/<int:lid>/result` | `cssd.load_result` | cssd_process | Load checks (`edit`): physical parameters, external / internal CI, PCD Pass / Fail (+ note); a failure fails the load (sets reprocessed); implant loads go to Quarantine. |
| POST | `/cssd/load/<int:lid>/release` | `cssd.release` | cssd_process | Release (`release`, not the operator or checker; implant loads only after a negative BI): packs Sterile with expiry = release + packaging shelf life. |
| POST | `/cssd/load/<int:lid>/early` | `cssd.early_release` | cssd_process | Early release of an implant load before its BI (`override`, `reason`). |
| POST | `/cssd/load/<int:lid>/bi` | `cssd.bi` | cssd_process | BI result (`edit`): Negative / Positive (positive fails an unreleased load or recalls a released one). |
| GET,POST | `/cssd/issue` | `cssd.issue` | cssd_process | Issue sterile packs (`issue`): `location_id`, `received_by_name`, `copy_code[]` / scanned `codes`; optional `ot_request_id` / `service_order_id` (pick list of mapped sets; the pack carries the patient and visit; the case's reserved packs are preselected, a pack reserved for another case is refused). |
| POST | `/cssd/pack/<int:pid>/use` | `cssd.use` | cssd_process | Record an issued pack used on a patient by MRN (`issue`; refused for another case's patient). |
| POST | `/cssd/expired` | `cssd.reprocess_expired` | cssd_process | Send expired sterile packs for reprocessing (`edit`). |
| GET | `/cssd/copy/<int:cid>` | `cssd.copy` | cssd_process | A set copy: instruments, current pack, full history. |
| GET | `/cssd/pack/<int:pid>/label` | `cssd.label` | cssd_process | Pack label 60 × 40 mm (Code 128 of the set barcode, load, expiry, implant flag; audited). |
| POST | `/cssd/put-away` | `cssd.put_away` | cssd_process | Put sterile packs in a storage bin (`edit`): `bin_code` (scanned), `codes` (packs); a pack already in another bin is moved (events Put away / Moved). |
| GET | `/cssd/reservations` | `cssd.reservations` | cssd_process | Scheduled surgeries with the sets their services need: needed / reserved / free sterile counts; lapsed reservations (surgery cancelled, completed, postponed or > 24 h past) are released on load. |
| POST | `/cssd/reservations/<int:rid>/reserve` | `cssd.reserve` | cssd_process | Reserve free sterile packs for OT request `rid` (`issue`): first expiry first, valid at the surgery's start; shortfall reported. |
| POST | `/cssd/reservations/<int:rid>/release` | `cssd.unreserve` | cssd_process | Release every pack reserved for OT request `rid` (`issue`). |
| POST | `/cssd/return-unused` | `cssd.return_unused` | cssd_process | Unused issued packs back to the sterile store (`edit`): scanned `codes`, `intact` confirmation required (seal, indicator, wrapping, dry, in date); expiry kept, issue / patient / acknowledgement cleared, put away again. |
| GET | `/cssd/allocation/` | `cssdalloc.index` | cssd_process | Department set requests for the CSSD (`show` open / all), urgent first. |
| GET | `/cssd/allocation/<int:rid>` | `cssdalloc.view` | cssd_process | A request: lines, decision, allocation of free sterile packs first expiry first (reserved packs skipped), packs issued and acknowledged. |
| POST | `/cssd/allocation/<int:rid>/decide` | `cssdalloc.decide` | cssd_process | Approve or reject a Requested request (`issue`): `decision` Approved / Rejected, `reason` (required to reject). |
| POST | `/cssd/allocation/<int:rid>/issue` | `cssdalloc.issue` | cssd_process | Issue packs for an approved request (`issue`): `copy_code[]` / `codes`, `received_by_name`; only requested sets up to their open quantity; status Partly issued / Issued. |
| GET | `/cssd/requests/` | `cssdreq.index` | cssd_requests | The departments' set requests (`show` open / all, `location_id`). |
| GET,POST | `/cssd/requests/new` | `cssdreq.new` | cssd_requests | New request (`create`): `location_id`, `priority` Routine / Urgent, `needed_by`, `set_id[]` + `qty[]` (1–50), note → CRQ… |
| GET | `/cssd/requests/<int:rid>` | `cssdreq.view` | cssd_requests | A request with its lines and the packs issued; acknowledge received packs. |
| POST | `/cssd/requests/<int:rid>/cancel` | `cssdreq.cancel` | cssd_requests | Cancel a request with nothing issued (`create`). |
| POST | `/cssd/requests/acknowledge` | `cssdreq.acknowledge` | cssd_requests | Confirm packs received at the destination (`acknowledge`): `pack_code[]` / scanned `codes`, `back`; issued packs only, once each; a request whose packs are all acknowledged becomes Received. |
| GET,POST | `/cssd/loaners/` | `cssdloan.index` | cssd_process | Loaner (vendor) sets (`show` open / all); POST receives one (`edit`): `vendor_id`, `name`, `ot_request_id`, `items` (`2 x name` per line), `implant`, `due_back`, `checked_by` (second person), note → LN…, a temporary set + copy that runs the normal cycle. |
| POST | `/cssd/loaners/<int:lid>/return` | `cssdloan.give_back` | cssd_process | Return a loaner set to the vendor (`edit`): only once washed or later; `count_ok` or `return_note`, `collected_by`; copy Retired, set inactive. |
| GET | `/cssd/loaners/implants` | `cssdloan.implants` | cssd_process | Implant register: `q` = GS1 / UDI barcode, GTIN, lot, serial or name → the patients who received it (audited view). |
| GET,POST | `/cssd/quality/nonconformances` | `cssdnc.nonconformances` | cssd_process | Non-conformances (`show` open / all, by the incident's status); POST records one (`edit`): `kind`, `code` (set / pack), `load_no`, `description`, `immediate_action` → NC… plus a Quality incident (category Sterilization / CSSD). |
| GET | `/cssd/quality/recalls` | `cssdnc.recalls` | cssd_process | Load recalls (`show` open / all) with notices recorded / due. |
| GET | `/cssd/quality/recalls/<int:rid>` | `cssdnc.recall` | cssd_process | A recall: notices (treating doctor per patient, infection control), packs and where they are, the sterilizer's other loads since its last negative BI. |
| POST | `/cssd/quality/load/<int:lid>/recall` | `cssdnc.recall_by_hand` | cssd_process | Recall a released load (`override`, `reason`): unused packs recalled, recall + non-conformance opened. |
| POST | `/cssd/quality/recalls/<int:rid>/more` | `cssdnc.recall_more` | cssd_process | Recall the ticked other loads (`override`, `load_id[]`), each with its own recall pointing to this load. |
| POST | `/cssd/quality/notice/<int:nid>` | `cssdnc.notify` | cssd_process | Record a recall notice (`edit`): `notified_to`, note. |
| POST | `/cssd/quality/recalls/<int:rid>/close` | `cssdnc.close` | cssd_process | Close a recall (`override`): every notice recorded, no recalled pack still out, `close_note`; a valid licence when required. |
| GET | `/cssd/dashboard/` | `cssddash.index` | cssd_process | CSSD dashboard: sets by stage, loads running / in quarantine, BI unread after 48 h, packs expiring within 7 days / expired / not in a bin, open requests, locations below par, recalls, non-conformances, repairs, loaners, machine QC due. |
| GET | `/cssd/dashboard/report` | `cssddash.report` | cssd_process | MIS for `from` – `to` (default last 30 days, ≤ 366): received, washes, packs, loads per sterilizer (failed / recalled / BI), Bowie-Dick failures, turnaround dirty → sterile, packs per location, consumables, non-conformances; `format=csv` (audited). |
| GET,POST | `/cssd/dashboard/par` | `cssddash.par` | cssd_process | Par levels per location × set with packs held, on order and short; POST (`edit`) `location_id`, `set_id`, `qty` 0–100 (0 removes). |
| POST | `/cssd/dashboard/par/<int:lid>/request` | `cssddash.request_shortfall` | cssd_process | Raise a set request for the location's shortfall (`edit`). |
| GET,POST | `/cssd/qc/` | `cssdqc.index` | cssd_process | Machine QC: per machine the due tests (Bowie-Dick daily – a steam sterilizer takes no load without today's passed test –, leak / soil / foil / seal weekly) and the log; POST records `machine_id`, `test`, `result` Pass / Fail (note required on failure), `cycle_no`, `lot` (`edit`). |
| GET,POST | `/cssd/qc/repairs` | `cssdqc.repairs` | cssd_process | Instrument repairs opened by inspection (damaged / missing): `show` open / all; POST `repair_id`, `status` (Sent for repair needs `vendor`, Condemned a note), `note` (`edit`). |
| GET,POST | `/master/cssd/` | `cssdmaster.sets` | cssd_setup | Instrument sets (code, name, items `qty x name [item code]`, packaging, implant flag, mapped services, copies to add). |
| GET,POST | `/master/cssd/sets` | `cssdmaster.sets` | cssd_setup | Same. |
| GET,POST | `/master/cssd/sets/<int:sid>` | `cssdmaster.sets` | cssd_setup | Edit a set. |
| GET,POST | `/master/cssd/machines` | `cssdmaster.machines` | cssd_setup | Sterilizers, washers, sealers with programs and the BI item. |
| GET,POST | `/master/cssd/machines/<int:mid>` | `cssdmaster.machines` | cssd_setup | Edit a machine. |
| GET,POST | `/master/cssd/packaging` | `cssdmaster.packaging` | cssd_setup | Packaging types: shelf life, CSSD store item and items per pack, stock in the CSSD sub-store. |
| GET,POST | `/master/cssd/packaging/<int:pid>` | `cssdmaster.packaging` | cssd_setup | Edit a packaging type. |
| GET,POST | `/master/cssd/locations` | `cssdmaster.locations` | cssd_setup | Where packs go: OT theatres, OPD clinics, procedure rooms, wards, ER, dental. |
| GET,POST | `/master/cssd/locations/<int:lid>` | `cssdmaster.locations` | cssd_setup | Edit a location. |
| GET,POST | `/master/cssd/checklists` | `cssdmaster.checklists` | cssd_setup | Inspection and packing checklist items: activate / deactivate, add (`stage`, `text`). |
| GET,POST | `/master/cssd/bins` | `cssdmaster.bins` | cssd_setup | Sterile store bins: `code` (scanned at put-away), `rack`, `shelf`, `bin`, note, active (refused inactive while it holds sterile packs). |
| GET,POST | `/master/cssd/bins/<int:bid>` | `cssdmaster.bins` | cssd_setup | Edit a bin. |

#### ADT

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/adt/` | `adt.dashboard` | adt_dashboard | ADT landing page: beds, today's movement, and what is waiting for ADT. |
| GET | `/adt/admission/<int:aid>` | `adt.view` | adt_inpatients | View |
| POST | `/adt/admission/<int:aid>/advise` | `adt.advise` | adt_inpatients | Advise |
| GET | `/adt/admission/<int:aid>/band` | `adt.patient_band` | adt_inpatients | Patient identification wristband (adult or infant size), with the MRN as a barcode. |
| POST | `/adt/admission/<int:aid>/cancel` | `adt.cancel_admission` | adt_inpatients | Cancel admission |
| POST | `/adt/admission/<int:aid>/discharge` | `adt.discharge` | adt_inpatients | Discharge |
| POST | `/adt/admission/<int:aid>/doctor` | `adt.change_doctor` | adt_inpatients | Change doctor |
| POST | `/adt/admission/<int:aid>/release-hold` | `adt.release_hold` | adt_inpatients | Release the held bed of a Hold transfer: no longer charged, goes to housekeeping. |
| POST | `/adt/admission/<int:aid>/return` | `adt.return_bed` | adt_inpatients | End a Temporary transfer (back to the own bed) or a Hold (back to the held bed); the bed left goes to housekeeping. |
| GET | `/adt/admission/<int:aid>/slip` | `adt.admission_slip` | adt_inpatients | Admission slip |
| POST | `/adt/admission/<int:aid>/transfer` | `adt.transfer` | adt_inpatients | Transfer: `transfer_type` Permanent (old bed to cleaning) / Hold (old bed held, both charged) / Temporary (OT / procedure bed, not charged); closes the open transfer request. |
| POST | `/adt/admission/<int:aid>/withdraw` | `adt.withdraw` | adt_inpatients | Withdraw |
| GET,POST | `/adt/admit` | `adt.admit` | adt_requests | Admit |
| GET | `/adt/beds` | `adt.beds` | adt_beds | Beds |
| POST | `/adt/beds/<int:bid>/block` | `adt.block_bed` | adt_beds | Block bed |
| GET | `/adt/census` | `adt.census_view` | adt_census | Census view |
| GET | `/adt/dashboard` | `adt.dashboard` | adt_dashboard | ADT landing page: beds, today's movement, and what is waiting for ADT. |
| GET | `/adt/inpatients` | `adt.inpatients` | adt_inpatients | Inpatients |
| GET | `/adt/requests` | `adt.requests` | adt_requests | Requests |
| POST | `/adt/requests/<int:rid>/acknowledge` | `adt.acknowledge_request` | adt_requests | Acknowledge an admission request (acknowledge): information for the ER only; admitting also acknowledges. |
| POST | `/adt/requests/<int:rid>/cancel` | `adt.cancel_request` | adt_requests | Cancel request |
| GET | `/adt/transfers` | `adt.transfers` | adt_transfers | Transfer requests from the ward: waiting (priority order; Transfer opens the admission's form pre-filled) and done / rejected in 7 days. |
| POST | `/adt/transfers/<int:tid>/reject` | `adt.reject_transfer` | adt_transfers | Reject a transfer request with a note the ward sees (edit). |

#### Blood Bank

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/blood-bank/donors/` | `bbdonor.index` | bb_donors | Active screening queue and registered donor registry (`q`, `status`, `blood_group` filters). |
| GET,POST | `/blood-bank/donors/new` | `bbdonor.create` | bb_donors | Register a blood donor (create): Saudi National ID / Iqama validation, optional patient MRN link, ABO/Rh, donor type. |
| GET,POST | `/blood-bank/donors/<int:did>` | `bbdonor.view` | bb_donors | Donor profile: demographics, active blocks, screening history (`edit` updates demographics). |
| POST | `/blood-bank/donors/<int:did>/block` | `bbdonor.block` | bb_donors | Apply permanent or temporary donor deferral block (`edit`). |
| POST | `/blood-bank/donors/<int:did>/unblock` | `bbdonor.unblock` | bb_donors | Lift a donor deferral block early with reason (`edit`). |
| POST | `/blood-bank/donors/<int:did>/screen` | `bbdonor.start_screening` | bb_donors | Start a new donation screening episode for an eligible donor against an ISBT product (`create`). |
| GET | `/blood-bank/donors/donation/<int:eid>` | `bbdonor.donation_view` | bb_donors | Donation screening summary: e-Questionnaire link/answers, verification controls, and physical exam status. |
| POST | `/blood-bank/donors/donation/<int:eid>/eq-link` | `bbdonor.send_eq_link` | bb_donors | Generate a single-use 24h public e-Questionnaire token link (`edit`). |
| GET,POST | `/blood-bank/donors/donation/<int:eid>/questionnaire` | `bbdonor.fill_questionnaire` | bb_donors | Staff manual questionnaire entry with conditional sub-questions, Yes/No & Choice validation, and PDPL consent (`edit`). |
| POST | `/blood-bank/donors/donation/<int:eid>/verify` | `bbdonor.verify_questionnaire` | bb_donors | Verify donor questionnaire: `pass` or `defer` with permanent/temporary block creation (permanent flags cannot be passed or downgraded to temporary) (`verify`). |
| POST | `/blood-bank/donors/donation/<int:eid>/cancel` | `bbdonor.cancel_donation` | bb_donors | Cancel an open screening episode before collection or deferral with `cancel_reason` (`edit`). |
| GET,POST | `/blood-bank/donors/donation/<int:eid>/exam` | `bbdonor.physical_exam` | bb_donors | Physical examination (weight, Hb, BP, pulse, temperature, arm check); auto-passes or auto-defers (`edit`). |
| GET | `/blood-bank/collection/` | `bbcollect.index` | bb_collection | Donations whose exam passed (Collect today) and the collections of a day (`day`). |
| GET,POST | `/blood-bank/collection/donation/<int:eid>` | `bbcollect.collect` | bb_collection | Collect blood (`create`): today's Fit exam and eligibility re-checked, ISBT 128 DIN allocated, one bag issued first expiry first from a Blood Bank store, times / volume / outcome / reaction; donation Collected, donor's last donation set, whole-blood unit in Quarantine. |
| GET | `/blood-bank/collection/<int:cid>` | `bbcollect.view` | bb_collection | Collection record: DIN with check character, bag batch, reaction, blood units. |
| GET | `/blood-bank/collection/<int:cid>/labels` | `bbcollect.labels` | bb_collection | Bag labels 100 × 50 mm (`print`, audited): Code 128 of `=DIN00`, eye-readable DIN with boxed ISO 7064 check character, product, expiry, quarantine (`copies` 1–6, `preview`). |
| GET | `/blood-bank/processing/` | `bbproc.index` | bb_processing | Collections to process: tabs Waiting / Reactive – decision needed / Released / Blocked (`tab`). |
| GET | `/blood-bank/processing/<int:cid>` | `bbproc.view` | bb_processing | Units, separation, ABO / Rh, infection test results with history and the reactive decision, release and manual release. |
| POST | `/blood-bank/processing/<int:cid>/separate` | `bbproc.separate` | bb_processing | Separate a quarantined whole-blood unit into 2 … bag-count components within the collected volume (`edit`); parent Processed. |
| POST | `/blood-bank/processing/<int:cid>/grouping` | `bbproc.grouping` | bb_processing | Record or correct ABO / Rh before release (`edit`). |
| POST | `/blood-bank/processing/<int:cid>/results` | `bbproc.results` | bb_processing | Enter TTI results for tests without one or marked for repeat (`edit`); Reactive / Indeterminate need `confirm_<test>`; results are never edited (attempts). |
| POST | `/blood-bank/processing/<int:cid>/decision/<int:rid>` | `bbproc.decision` | bb_processing | Reactive / indeterminate result (`edit`): `choice=block` (Permanent, or Temporary with `block_days`; every unit of the donation discarded, donor blocked, source TTI reactive) or `choice=repeat` (new attempt allowed). |
| POST | `/blood-bank/processing/<int:cid>/release` | `bbproc.release` | bb_processing | Release quarantined units to stock (`release`): every test's latest result Non-reactive, group recorded and matching the donor, by someone who entered no result or the grouping; also confirms units released untested. |
| POST | `/blood-bank/processing/<int:cid>/manual` | `bbproc.manual_request` | bb_processing | Ask for a manual release before testing is complete, with a reason (`override`); refused with a reactive / indeterminate result, a blocked donor or no group. |
| POST | `/blood-bank/processing/<int:cid>/manual/<int:mid>` | `bbproc.manual_verify` | bb_processing | Second person (`override`, not the requester): `choice=approve` (units Available, marked untested) or `reject` (note); the requester may `withdraw`. |
| GET | `/blood-bank/stock/` | `bbstock.index` | bb_stock | Available units by product × group, tabs Available / Expiring soon (72 h) / Quarantine / Expired / Discarded, filters `product`, `group`. |
| GET | `/blood-bank/stock/unit/<int:uid>` | `bbstock.unit` | bb_stock | Unit record: group, volume, expiry, storage range, release / discard, other units of the donation. |
| POST | `/blood-bank/stock/unit/<int:uid>/discard` | `bbstock.discard` | bb_stock | Discard an Available or quarantined unit with a reason (`discard`; Other needs a note). |
| GET | `/blood-bank/stock/unit/<int:uid>/label` | `bbstock.label` | bb_stock | One unit's label with its group after release, UNTESTED flag when released manually (`print`, audited). |
| GET | `/blood-bank/requests/` | `bbreq.index` | bb_requests | Blood requests: tabs Open (Emergency, Urgent first) / Completed / Cancelled; units ready per product, sample group. |
| GET | `/blood-bank/requests/<int:rid>` | `bbreq.bb_view` | bb_requests | Redirects to the shared request page. |
| POST | `/blood-bank/requests/<int:rid>/sample` | `bbreq.receive_sample` | bb_requests | Receive the patient's sample (`edit`): taken at / by, tube label checked; sample number BBS…. |
| POST | `/blood-bank/requests/sample/<int:sid>/reject` | `bbreq.reject_sample` | bb_requests | Reject a sample with a reason (`edit`); its reservations are freed. |
| POST | `/blood-bank/requests/sample/<int:sid>/result` | `bbreq.sample_result` | bb_requests | Group, Rh and antibody screen (`edit`, setting *Blood Bank*; saved as authorised); a group differing from the patient's earlier authorised group is refused. |
| POST | `/blood-bank/requests/<int:rid>/select` | `bbreq.select_units` | bb_requests | Reserve units (`edit`) the patient may receive (compatibility, two-sample rule) within the requested counts; guarded so a unit is reserved once; red cells / whole blood wait for a cross-match, other components are group-selected. |
| POST | `/blood-bank/requests/<int:rid>/crossmatch` | `bbreq.crossmatch` | bb_requests | Cross-match results (`edit`, setting *Blood Bank*): method (IAT when the screen is positive) and result; incompatible frees the unit. |
| POST | `/blood-bank/requests/crossmatch/<int:xid>/cancel` | `bbreq.cancel_xm` | bb_requests | Release a reserved unit back to stock (`edit`). |
| POST | `/blood-bank/issue/request/<int:rid>` | `bbissue.issue` | bb_requests | Issue reserved units with an authorised compatible cross-match on a valid sample (`issue`): consent confirmed (or Emergency), not expired / recalled, `untested_<xm>` acknowledgement for units released untested, `received_by_name`; guarded Reserved → Issued; charged via the product's service (OP order / IP account) or *not charged* noted; redirects to the slip. |
| POST | `/blood-bank/issue/request/<int:rid>/emergency` | `bbissue.emergency` | bb_requests | Emergency issue without cross-match (`override`, Emergency requests, `reason`): group O red cells (RhD-negative unless known RhD-positive, male or ≥ 50), AB plasma, any platelets / cryo. |
| GET | `/blood-bank/issue/request/<int:rid>/slip` | `bbissue.slip` | bb_requests | Issue slip (A5, `ids` = issues, else all; audited): patient, group, units with DIN + check character, cross-match / EMERGENCY / untested flags, bedside instructions, signatures. |
| POST | `/blood-bank/issue/<int:iid>/return` | `bbissue.return_unit` | bb_requests | Return a unit not yet started (`edit`, `reason`, `cold_chain`): within `return_minutes` with the cold chain → stock, else discarded; the charge is reversed (IP line removed, unbilled OP order cancelled, billed OP noted for refund). |
| POST | `/blood-bank/issue/request/<int:rid>/complete` | `bbissue.complete` | bb_requests | Complete a request (`edit`); reserved units not issued go back to stock. |
| GET | `/blood-bank/issue/reactions` | `bbissue.reactions` | bb_requests | Transfusion reactions: Open / All. |
| GET,POST | `/blood-bank/issue/reactions/<int:xid>` | `bbissue.reaction` | bb_requests | Reaction report with vitals; close with investigation and outcome (`edit`). |
| GET | `/nursing/transfusion/` | `bbtx.index` | nursing_transfusion | Blood issued to the wards (to start, running, ended today) with the start-before time. |
| GET | `/nursing/transfusion/<int:iid>` | `bbtx.view` | nursing_transfusion | Bedside check, transfusion with vital signs, reaction report. |
| POST | `/nursing/transfusion/<int:iid>/check` | `bbtx.check` | nursing_transfusion | Bedside two-person check (`edit`): `scan_mrn` (wristband), `scan_unit` (`=DIN00` / DIN), `product_code`, `second_checker_id` (another active user), three confirmations; wrong patient / unit refused and logged (`bb_bedside_logs`). |
| POST | `/nursing/transfusion/<int:iid>/start` | `bbtx.start` | nursing_transfusion | Start after the check (`edit`): not recalled / expired, within `completion_hours` of issue; pre vitals (temperature, pulse, BP required). |
| POST | `/nursing/transfusion/<int:iid>/vitals` | `bbtx.vitals` | nursing_transfusion | Vital signs at 15 min / during (`edit`). |
| POST | `/nursing/transfusion/<int:iid>/end` | `bbtx.end` | nursing_transfusion | End (`edit`): post vitals, `volume_ml`; unit Transfused; `over_time` past the completion window. |
| POST | `/nursing/transfusion/<int:iid>/reaction` | `bbtx.reaction` | nursing_transfusion | Reaction (`edit`): type, severity, symptoms, actions, vitals; stops a running transfusion; severe / life-threatening also reported as a sentinel incident (Blood / transfusion). |

#### EMR

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| POST | `/critical/<int:aid>/acknowledge` | `critical.acknowledge` | emr_critical | Acknowledge |
| GET | `/critical/emr` | `critical.doctor_list` | emr_critical | Doctor list |
| GET | `/emr/ews-alerts` | `ews.doctor_list` | emr_ews | Early warning alerts of the doctor's visits (NEWS2 Low-medium / Medium / High or sepsis screen positive); `show` = open / done, `q`. |
| POST | `/emr/ews-alerts/<int:aid>/acknowledge` | `ews.acknowledge` | emr_ews | Acknowledge an open alert (acknowledge): `ack_note` (action taken, required), `back`. |
| GET | `/er/` | `er.board` | er_board | ER board: open ER visits (not triaged first, then triage level, arrival), waiting time, bay, doctor; refreshes every minute. |
| GET,POST | `/er/quick` | `er.quick` | er_board | Quick registration (register): names optional (unknown patient), gender, age or date of birth, phone, doctor (ER type), arrival_mode, er_bay, brought_by, chief_complaint; creates the patient and the ER visit (self pay). |
| GET,POST | `/er/<int:eid>/disposition` | `er.disposition` | er_board | Record how the patient leaves the ER (edit): disposition Discharged / Transferred out / LAMA / Absconded / Deceased, note required; closes the visit; refused while an admission request is waiting (ADT admitting sets Admitted). |
| GET,POST | `/er/<int:eid>/details` | `er.details` | er_board | ER flags (POST edit): er_trauma, er_mlc (needs er_mlc_note; can't be unmarked), er_mlc_no; with the visit's Code Blue log. |
| POST | `/er/<int:eid>/code-blue` | `er.code_blue` | er_board | Call a Code Blue for the ER patient (edit): one running at a time. |
| POST | `/er/<int:eid>/ems-handover` | `er.ems_handover` | er_board (edit) | Record the handover of a patient brought by an outside ambulance (SRCA 997, another hospital, private EMS) in ATMIST form. |
| POST | `/er/code-blue/<int:cid>/end` | `er.end_code_blue` | er_board | End a Code Blue (edit): outcome, team_leader required, team, notes. |
| POST | `/er/<int:eid>/bay` | `er.set_bay` | er_board | Move / free the bay (edit); one open ER visit per bay. |
| GET,POST | `/er/patient/<int:pid>/identify` | `er.identify` | er_board | Identify an unknown patient (register): first / last name, gender, date of birth, phone; MRN and records kept. |
| GET,POST | `/emr/ot/request/new` | `otdoc.new` | emr_patients | Surgery request (consult) on visit `?eid=`: service_id[] / side[] (Surgery services), primary, diagnosis, surgeon_id, assistant_id, urgency, planned_date, planned_minutes, anaesthesia_type_id, theatre_id, room_category_id, blood_units, implants_note, equipment_note, notes; saves the estimate. |
| GET | `/emr/ot/request/<int:rid>` | `otdoc.view` | emr_patients / ot_requests | Surgery request with its estimate (shared: EMR or OT staff). |
| GET,POST | `/emr/blood/request/new` | `bbreqdoc.new` | emr_patients | Request blood (`consult`, `eid`, optional `ot_request_id` – red cells prefilled from the surgery's blood units): units per category, priority, needed by, Hb, indication, doctor, consent (required except Emergency). |
| GET | `/emr/blood/request/<int:rid>` | `bbreqdoc.view` | emr_patients or bb_requests (shared, checked in the view) | Blood request page: items reserved / ready, the patient's authorised group (two-sample confirmation), samples, units and cross-matches; blood bank actions by privilege. |
| GET | `/emr/blood/request/<int:rid>/label` | `bbreqdoc.label` | emr_patients or bb_requests (shared) | Sample tube label 50 × 25 mm: patient, MRN, date of birth, request number as Code 128 (audited; `copies` 1–4, `preview`). |
| POST | `/emr/blood/request/<int:rid>/cancel` | `bbreqdoc.cancel` | emr_patients consult or bb_requests edit (shared, checked in the view) | Cancel an open request with a reason (refused once blood is issued); reservations freed. |
| GET,POST | `/emr/ot/request/<int:rid>/edit` | `otdoc.edit` | emr_patients | Edit a planned request (consult; Requested / PAC done / Postponed) and re-estimate. |
| POST | `/emr/ot/request/<int:rid>/estimate` | `otdoc.recalc` | emr_patients | Recalculate the estimate with today's tariff (consult). |
| GET | `/emr/ot/request/<int:rid>/estimate/print` | `otdoc.print_estimate` | emr_patients / ot_requests | A4 estimate for counselling / pre-authorisation (audited). |
| POST | `/emr/ot/request/<int:rid>/cancel` | `otdoc.cancel` | emr_patients | Cancel a planned request with a reason (consult). |
| POST | `/emr/ot/request/<int:rid>/consent/<kind>` | `otdoc.prepare_consent` | emr_patients | Prepare the surgery or blood consent (consult): text copied with the patient's details. |
| POST | `/emr/ot/consent/<int:cid>/sign` | `otdoc.sign_consent` | emr_patients | Record a surgery / blood consent signed (consult): signer_name, signer_relation, witness, doctor_id, signed_on. |
| POST | `/emr/ot/consent/<int:cid>/withdraw` | `otdoc.withdraw_consent` | emr_patients | Withdraw a surgery / blood consent with a reason (consult). |
| GET | `/emr/ot/consent/<int:cid>/print` | `otdoc.print_consent` | emr_patients / ot_pac / ot_requests | A4 consent with signature lines (shared, audited). |
| GET | `/ot/pac/` | `otpac.index` | ot_pac | Pre-anaesthesia check: requests to assess (none yet or deferred) and assessed. |
| GET,POST | `/ot/pac/request/<int:rid>` | `otpac.pac` | ot_pac | Check-up page; POST (create): anaesthetist_id, cm_<n> conditions, history, current_meds, mallampati, mouth_opening, neck_movement, dentition, vitals, investigations, asa, asa_emergency, decision (Fit / Fit with high risk / Deferred / Unfit), decision_reason, anaesthesia_type_id, npo, premedication, notes. |
| POST | `/ot/pac/request/<int:rid>/consent` | `otpac.prepare_consent` | ot_pac | Prepare the anaesthesia consent (create). |
| POST | `/ot/pac/consent/<int:cid>/sign` | `otpac.sign_consent` | ot_pac | Record the anaesthesia consent signed (create). |
| POST | `/ot/pac/consent/<int:cid>/withdraw` | `otpac.withdraw_consent` | ot_pac | Withdraw the anaesthesia consent (create). |
| GET | `/ot/schedule/` | `otsched.index` | ot_schedule | OT list of `?date=` per theatre (team, ward pre-op status) and the requests waiting to be booked with their readiness. |
| GET,POST | `/ot/schedule/request/<int:rid>` | `otsched.book` | ot_schedule | Book / reschedule (edit): theatre_id, start, minutes, anaesthetist_id, scrub_nurse, team_note, override_reason (Emergency not ready); no overlap per theatre, per surgeon, or with an IVF booking of the same room. |
| POST | `/ot/schedule/request/<int:rid>/postpone` | `otsched.postpone` | ot_schedule | Postpone with a reason (edit); the booking is cleared. |
| GET | `/nursing/preop/` | `otpreop.index` | ot_preop | Scheduled operations of `?date=` and the next day with the ward checklist status. |
| GET,POST | `/nursing/preop/request/<int:rid>` | `otpreop.checklist` | ot_preop | Ward pre-op checklist (edit): ticks id_band … gown, vitals, note, send=1 sends the patient to OT (all ticks, vitals and signed consents, or an emergency booking with a note). |
| GET | `/ot/case/` | `otcase.index` | ot_case | Theatre cases: booked, in theatre, in recovery and today's completed operations with their stage. |
| GET | `/ot/case/<int:rid>` | `otcase.case` | ot_case | The operation's page: sign in, time out, anaesthesia record, vitals chart, operation note, sign out, recovery. |
| POST | `/ot/case/<int:rid>/cssd` | `otcase.cssd_use` | ot_case | Confirm the CSSD packs issued for the operation (`edit`): ticked `pack_id` → Used on the case (patient traceability), the rest Returned unused. |
| POST | `/ot/case/<int:rid>/implant` | `otcase.implant` | ot_case | Record an implant placed (`edit`): `udi` (GS1: GTIN, expiry, lot, serial; Item Master matched by GTIN) or `description`, `lot` / `serial` (one required), `expiry` (expired refused), `qty`, `site`, `loaner_id`; linked to the OT charge line of the same item. |
| POST | `/ot/case/<int:rid>/implant/<int:uid>/remove` | `otcase.implant_remove` | ot_case | Mark an implant record entered in error (`edit`, `reason`); kept, left out of the register. |
| GET | `/ot/case/<int:rid>/note/print` | `otcase.note_print` | ot_case | The printable operation note (procedures, findings, details, implants, specimens, anaesthesia record, recovery, signature lines). |
| POST | `/ot/case/<int:rid>/specimen` | `otcase.send_specimen` | ot_case (edit) | Send a surgical specimen to histopathology as a billed laboratory order (`service_id` of a Histopathology / Cytology service, `site`); the pathology module receives it. |
| POST | `/ot/case/<int:rid>/<step>` | `otcase.save` | ot_case | Record a step (edit), in order: `sign_in` (WHO checks, in_room_at; ward sent or emergency), `time_out` (checks, antibiotic given + detail / na, incision_at), `anaesthesia` (anaesthesia_type_id, airway, airway_detail, agents, start / end, fluids, blood, losses, urine), `vitals` (at, bp, pulse, spo2, etco2 / pain + aldrete in recovery), `op_note` (service_id[] / side[] done, findings, details, complications, implants, specimens, drains, surgery_end_at), `sign_out` (checks, counts correct / discrepancy + note, out_of_room_at), `recovery` (destination, recovery_out_at, note; last Aldrete ≥ 9 unless ICU). |
| GET | `/ot/billing/` | `otbill.index` | ot_billing | Operations signed out: to charge, and charged (total, bill). |
| GET,POST | `/ot/billing/<int:rid>` | `otbill.charge` | ot_billing | The final charge from the operation record (`ot_tariff.compute` with actual values); POST (edit): amount_<i> per line, reason when a line differs; posted once onto the IP account (admitted, no final bill) or a day-case Services bill. |
| POST | `/ot/billing/<int:rid>/item` | `otbill.add_item` | ot_billing | Issue an implant / consumable onto the charge's bill (edit): store_id, item_id, qty, note; first expiry first at the payer's price. |
| GET | `/ot/reports/` | `otreport.index` | ot_reports | Operations of `?from=` / `?to=` by theatre and surgeon (cases, emergencies, minutes, charged), postponed and cancelled with reasons. |
| GET | `/ot/` | `ot.index` | ot_requests | Surgery requests: `?status=` (open / a status / all), `?date=` planned date. |
| GET,POST | `/master/ot-tariff/` | `ottariff.index` | ot_tariff | OT Tariff (POST edit, `what` = settings / rooms / anaesthesia / theatre / procedures / consent texts). |
| GET | `/emr/` | `emr.index` | emr_patients | Index |
| POST | `/emr/allergies/<int:aid>/close` | `allergies.close` | emr_patients | Close |
| POST | `/emr/allergies/<int:aid>/reactions` | `allergies.add_reaction` | emr_patients | Add reaction |
| POST | `/emr/allergies/patient/<int:pid>` | `allergies.add` | emr_patients | Record an allergy with its reactions; for an allergen already on the list, add the new reactions to it. |
| GET | `/emr/allergies/patient/<int:pid>/check` | `allergies.check` | emr_patients or nursing_verbal | Allergies a medicine being prescribed matches (for the warning before saving). |
| POST | `/emr/allergies/patient/<int:pid>/nka` | `allergies.set_nka` | emr_patients | Record "no known allergies" (asked, none found), or clear it. |
| POST | `/emr/allergies/reaction/<int:rid>/remove` | `allergies.remove_reaction` | emr_patients | Remove reaction |
| GET | `/emr/drugs/generic/<int:gid>` | `drugsearch.generic_doses` | emr_patients or nursing_verbal | The generic's active recommended doses, each with its active brands. |
| GET | `/emr/drugs/search` | `drugsearch.search` | emr_patients or nursing_verbal | Generics for the prescribing picker, by generic name or by a brand name (which preselects it). |
| POST | `/emr/encounter/<int:eid>/call` | `emr.call_token` | emr_patients | Call token |
| POST | `/emr/encounter/<int:eid>/complete` | `emr.complete` | emr_patients | Last step of the EMR entry (after the optional medicines). |
| POST | `/emr/encounter/<int:eid>/edit` | `emr.edit_visit` | emr_patients | Open a closed visit for changes (until 23:59 of the day it was closed); 'done' ends the editing. |
| GET | `/emr/encounter/<int:eid>/note-form` | `emr.note_form` | emr_patients | The headings of a note template, to fill in inside the EMR entry. |
| POST | `/emr/encounter/<int:eid>/notes` | `emr.save_notes` | emr_patients | Save notes |
| GET | `/emr/encounter/<int:eid>/prescription` | `emr.prescription` | emr_patients | Prescription |
| GET | `/emr/icd10` | `emr.icd_search` | emr_patients | ICD-10 codes for the diagnosis picker: matches for q, or the user's most used codes. |
| POST | `/emr/ip/admission/<int:aid>/advise` | `ipemr.advise_emr` | emr_patients | Advise emr |
| POST | `/emr/ip/admission/<int:aid>/transfer-request` | `ipemr.transfer_request_emr` | emr_patients | Doctor asks ADT for a transfer (type, category / station, priority, reason); one open per admission (consult). |
| POST | `/emr/ip/admission/<int:aid>/withdraw` | `ipemr.withdraw_emr` | emr_patients | Withdraw emr |
| POST | `/emr/ip/encounter/<int:eid>/request` | `ipemr.request_admission` | emr_patients | Request admission |
| POST | `/emr/ip/request/<int:rid>/cancel` | `ipemr.cancel_request_emr` | emr_patients | Cancel request emr |
| POST | `/emr/ip/request/<int:rid>/medicine` | `ipemr.request_medicine` | emr_patients | Request medicine |
| GET | `/emr/ip/request/<int:rid>/orders` | `ipemr.request_orders` | emr_patients | Request orders |
| POST | `/emr/ip/request/<int:rid>/services` | `ipemr.request_services` | emr_patients | Request services |
| POST | `/emr/ip/request/order/<int:oid>/remove` | `ipemr.remove_request_order` | emr_patients | Remove request order |
| POST | `/emr/ip/transfer-request/<int:tid>/cancel` | `ipemr.cancel_transfer_emr` | emr_patients | Cancel the open transfer request (consult). |
| GET | `/emr/ip/admission/<int:aid>/discharge-summary` | `ipemr.summary` | emr_patients | Discharge summary: the draft form (sections copied from the chart) or the verified summary. |
| POST | `/emr/ip/admission/<int:aid>/discharge-summary` | `ipemr.summary_save` | emr_patients | `action` start / save / refresh (copy from the chart again) / verify (verify privilege; required sections) / reopen (with reason) (consult). |
| GET | `/emr/ip/admission/<int:aid>/discharge-summary/print` | `ipemr.summary_print` | emr_patients | Printable discharge summary, A4 (print, audited). |
| POST | `/emr/medication/<int:mid>/delete` | `emr.delete_medication` | emr_patients | Delete medication |
| POST | `/emr/medication/<int:mid>/stop` | `emr.stop_medication` | emr_patients | Stop medication |
| POST | `/emr/orders/<int:oid>/cancel` | `orders.cancel` | emr_patients | Cancel |
| POST | `/emr/orders/encounter/<int:eid>` | `orders.place` | emr_patients | Place |
| GET | `/emr/orders/requisition/<order_no>` | `orders.requisition` | emr_patients | The requisition slip, grouped by the department that performs the services. |
| GET | `/emr/orders/services` | `orders.services_json` | emr_patients or nursing_verbal | Active services for the order picker. |
| GET | `/emr/patient/<int:pid>` | `emr.chart` | emr_patients | Chart |
| POST | `/emr/patient/<int:pid>/medications` | `emr.add_medication` | emr_patients | Add medication |
| GET | `/emr/patient/<int:pid>/photo` | `emr.photo` | emr_patients | Photo |
| POST | `/emr/patient/<int:pid>/reports` | `emr.add_report` | emr_patients | Add report |
| POST | `/emr/report/<int:rid>/delete` | `emr.delete_report` | emr_patients | Delete report |
| GET | `/emr/report/<int:rid>/file` | `emr.report_file` | emr_patients | Report file |
| GET | `/emr/result/<int:rid>` | `emr.diag_result` | emr_patients | An authorised lab / radiology / cardiology result of the patient. |
| GET | `/emr/verbal-orders/` | `verbalverify.index` | emr_verbal | The signed-in doctor's verbal orders awaiting verification (overdue after 24 h) and those verified in the last 7 days. |
| POST | `/emr/verbal-orders/verify` | `verbalverify.verify` | emr_verbal | Verify the ticked verbal orders; only the doctor who gave them (verify). |

#### Front Office

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/appointments/` | `appointments.index` | appointments | Index |
| GET | `/appointments/<int:aid>` | `appointments.view` | appointments | View (with the insurance eligibility of the patient's policies) |
| POST | `/appointments/<int:aid>/eligibility` | `appointments.check_eligibility` | ins_eligibility (create) | Run the eligibility check of every policy now (NPHIES when switched on, else local). |
| POST | `/appointments/<int:aid>/link-patient` | `appointments.link_existing` | appointments | The caller turned out to be a registered patient: use that record. |
| GET | `/appointments/<int:aid>/print` | `appointments.print_slip` | appointments | Printable appointment slip for the patient. |
| GET,POST | `/appointments/<int:aid>/reschedule` | `appointments.reschedule` | appointments | Reschedule |
| POST | `/appointments/<int:aid>/status` | `appointments.set_status` | appointments | Set status |
| GET,POST | `/appointments/new` | `appointments.create` | appointments | Create |
| GET | `/appointments/patient-search` | `appointments.patient_search` | appointments | Patient search |
| GET | `/appointments/slots` | `appointments.slots` | appointments | Slots |
| GET,POST | `/portal/login` | `portal.login` | public (portal session) | Patient sign-in with MRN or ID and password; 5 failures lock 15 minutes; separate from staff sign-in. |
| GET,POST | `/portal/activate` | `portal.activate` | public | Open an account: MRN + date of birth + activation code, password rules, privacy notice accepted. |
| POST | `/portal/logout` | `portal.logout` | public (portal session) | Sign out of the portal. |
| POST | `/portal/switch` | `portal.switch` | portal session | Act for an own child under 18 linked on the family record (P-6 proxy). |
| GET | `/dialysis/x/patient/<int:dp_id>/labs` | `dialx.labs` | dialysis (view) | Monthly lab dashboard (12 months): Hb, albumin, phosphate, calcium, potassium, PTH, Kt/V, URR against KDIGO / KDOQI targets. |
| POST | `/dialysis/x/patient/<int:dp_id>/modality` | `dialx.modality` | dialysis (edit) | Set the modality HD / PD. |
| GET,POST | `/dialysis/x/patient/<int:dp_id>/pd` | `dialx.pd` | dialysis (view; prescription needs emr_patients:consult, diary dialysis:create) | PD prescription (CAPD / APD) and exchange diary. |
| GET | `/dialysis/x/pd-alerts` | `dialx.pd_alerts` | dialysis (view) | Cloudy bags and exit-site problems not yet reviewed. |
| POST | `/dialysis/x/pd-log/<int:lid>/review` | `dialx.review` | dialysis (edit) | Close a PD alert with the action taken. |
| GET,POST | `/portal/pd/` | `portalpd.diary` | portal session | Patient's PD exchange diary (PD patients only). |
| POST | `/emr/pro/<int:pid>/send` | `prodoc.send` | emr_patients (consult) | P-9: send a PRO questionnaire (PHQ-9, GAD-7, pain) to the patient's portal; one pending per instrument. |
| POST | `/emr/pro/<int:rid>/ack` | `prodoc.ack` | emr_patients (consult) | P-9: acknowledge a PHQ-9 self-harm alert with the action taken. |
| GET | `/emr/pro/alerts` | `prodoc.alerts` | emr_patients (view) | P-9: open PHQ-9 self-harm alerts. |
| GET | `/emr/pro/experience` | `prodoc.experience` | patient_experience (view) | P-8: satisfaction survey results – averages, NPS, low scores. |
| GET,POST | `/governance/accreditation` | `gov.accreditation` | accreditation (view; POST edit) | AC: import the standards CSV (code, chapter, standard, esr) and start a self-assessment. |
| GET | `/governance/accreditation/<int:aid>` | `gov.assessment` | accreditation (view) | AC: self-assessment by chapter with score %, ESR gaps and overdue action plans. |
| POST | `/governance/accreditation/<int:aid>/score/<int:sid>` | `gov.score` | accreditation (edit) | AC: score a standard; Met needs evidence, a gap needs owner and due date; ESR flagged. |
| GET | `/governance/accreditation/evidence/<int:xid>` | `gov.evidence` | accreditation (view) | AC: evidence file (uploads.send). |
| GET,POST | `/governance/breach/report` | `gov.breach_report` | signed in | PB: any staff member reports a suspected personal data breach (72-hour clock starts at discovery). |
| GET | `/governance/breaches` | `gov.breaches` | privacy_breaches (view) | PB: breach register with SDAIA due / overdue; `?format=csv` (audited). |
| GET | `/governance/breaches/<int:bid>` | `gov.breach` | privacy_breaches (view) | PB: breach detail. |
| POST | `/governance/breaches/<int:bid>/<step>` | `gov.breach_step` | privacy_breaches (edit) | PB: step = assess (likelihood × severity; health data never Low) / sdaia (all required items, reference, late reason after 72 h) / subjects / close (contained, root cause, actions, notifications done). |
| GET,POST | `/governance/hand-hygiene` | `gov.hand_hygiene` | hh_audits (view; POST create) | HH: WHO 5 Moments observation session; compliance by area, profession, moment against the target. |
| GET | `/icu/bundles/<int:iid>` | `icub.episode` | icu (view) | I3: bundles due today (VAP / CLABSI / CAUTI by device), sedation hold, monitor readings to validate. |
| POST | `/icu/bundles/<int:iid>/check/<bundle>` | `icub.check` | icu (edit) | I3: record a daily bundle; every element answered, No needs the corrective action; all-or-none compliance. |
| POST | `/icu/bundles/<int:iid>/sedation` | `icub.sedation` | icu (edit) | I3: daily sedation hold (ventilator days); exclusion, RASS before / after, outcome, failure signs, SBT. |
| GET | `/icu/bundles/compliance` | `icub.compliance` | icu (view) | I3: bundle compliance %, device-days, confirmed device infections per 1000 device-days, SAT counts. |
| GET,POST | `/icu/infusions/<int:iid>` | `icuinf.episode` | icu (view; POST create) | ICU2 infusions: start / change dose (new line, old stopped) with the mL/h from dose, weight and strength; above the usual maximum needs a reason; one running line per drug. |
| POST | `/icu/infusions/line/<int:lid>/stop` | `icuinf.stop` | icu (create) | Stop an infusion. |
| POST | `/icu/infusions/<int:iid>/stemi` | `icuinf.stemi` | icu (create) | CCU STEMI times (door, ECG, balloon or needle); targets door-to-ECG ≤ 10, door-to-balloon ≤ 90, door-to-needle ≤ 30 min. |
| POST | `/icu/bundles/feed` | `icub.feed` | device key (X-Device-Key, `ICU_DEVICE_KEYS` / `HMS_ICU_DEVICE_KEYS`; public, no CSRF) | I3: monitor gateway posts a reading (MRN, observed_at ≤ 24 h, values in range) → Pending; JSON 201 / 400 / 401 / 404. |
| POST | `/icu/bundles/reading/<int:rid>/<action>` | `icub.reading` | icu (edit) | I3: accept a monitor reading into the flowsheet or reject it with a reason. |
| GET,POST | `/oncology/x/<int:eid>/followup` | `oncx.followup` | oncology (view; POST edit) | ONC2: survival follow-up (3-monthly to 2 y, 6-monthly to 5 y, then yearly); death closes the episode. |
| GET,POST | `/oncology/x/<int:eid>/rt` | `oncx.rt` | oncology (view; POST create) | ONC2: radiotherapy courses of the episode; prescribe a course (dose, fractions, technique). |
| GET,POST | `/oncology/x/boards` | `oncx.boards` | oncology (view; POST create) | ONC2: tumour board meetings; schedule one. |
| GET | `/oncology/x/boards/<int:bid>` | `oncx.board` | oncology (view) | ONC2: meeting with its cases. |
| POST | `/oncology/x/boards/<int:bid>/case` | `oncx.board_case` | oncology (create) | ONC2: add an active episode with the question. |
| POST | `/oncology/x/boards/<int:bid>/held` | `oncx.board_held` | oncology (edit) | ONC2: mark held – at least three disciplines and a chair. |
| POST | `/oncology/x/boards/case/<int:cid>/decide` | `oncx.board_decide` | oncology (edit) | ONC2: recommendation at a held meeting; copied to the episode's MDT decision. |
| POST | `/oncology/x/rt/<int:cid>/<step>` | `oncx.rt_step` | oncology (edit; approve needs verify) | ONC2: step = consent / simulate / plan / approve (not the planner) / physics (a third person) / stop (reason). |
| POST | `/oncology/x/rt/<int:cid>/fraction` | `oncx.fraction` | oncology (administer) | ONC2: deliver a fraction – second therapist, imaging (first fraction), one a day, never above the prescribed total. |
| GET | `/oncology/x/survival` | `oncx.survival` | oncology (view) | ONC2: Kaplan–Meier overall survival at 1 / 3 / 5 years by site; overdue follow-up. |
| GET | `/portal/more/discharge` | `portalx.discharge` | portal session | P-7: the patient's verified discharge summaries (audited). |
| GET,POST | `/portal/more/questionnaires` | `portalx.questionnaires` | portal session | P-9: answer a PRO questionnaire; PHQ-9 item 9 above 0 alerts the doctor and shows urgent help. |
| GET,POST | `/portal/more/survey` | `portalx.survey` | portal session | P-8: rate a closed visit of the last 30 days (once). |
| POST | `/radiology/x/book` | `radx.book` | rad_worklist (edit) | RAD-1: book an exam on a machine; no overlap, not in downtime, not in the past. |
| POST | `/radiology/x/book/<int:bid>/cancel` | `radx.unbook` | rad_worklist (edit) | RAD-1: cancel a booking with a reason. |
| GET | `/radiology/x/doses` | `radx.doses` | rad_worklist (view) | RAD-3: dose register, cumulative dose by MRN, reference levels. |
| POST | `/radiology/x/downtime` | `radx.downtime` | rad_worklist (edit) | RAD-1: machine downtime; lists bookings that fall in it. |
| POST | `/radiology/x/drl` | `radx.drl_save` | rad_authorise (view) | RAD-3: diagnostic reference level per service and measure. |
| POST | `/radiology/x/order/<int:oid>/approve` | `radx.approve` | rad_authorise (view) | RAD-2: radiologist approval with justification (not the person who screened). |
| POST | `/radiology/x/order/<int:oid>/call` | `radx.call` | rad_worklist (create) | RAD-4: record the call of a critical / urgent finding (who, how, read-back). |
| POST | `/radiology/x/order/<int:oid>/dose` | `radx.dose` | rad_worklist (edit) | RAD-3: record the dose (DLP / DAP / activity); above the DRL needs a justification. |
| POST | `/radiology/x/order/<int:oid>/finding` | `radx.finding` | rad_worklist (create) | RAD-4: flag a Critical / Urgent / Incidental finding before authorisation. |
| GET,POST | `/radiology/x/order/<int:oid>/screening` | `radx.screen` | rad_worklist (view; POST edit) | RAD-2: safety screening – pregnancy, contrast (eGFR, reaction, metformin), MRI implant. |
| GET | `/radiology/x/schedule` | `radx.schedule` | rad_worklist (view) | RAD-1: machine schedule for a day, exams waiting, downtime. |
| GET | `/portal/` | `portal.home` | portal session | Next appointments, released results, amount due. |
| GET | `/portal/appointments` | `portal.appointments` | portal session | Appointments; no-show booking block shown (audited view). |
| GET,POST | `/portal/appointments/book` | `portal.book` | portal session | Book a free slot through frontdesk.booking_problems (sessions, blocks, no-show block, telemedicine sessions) and the doctor's licence check. |
| POST | `/portal/appointments/<int:aid>/cancel` | `portal.cancel` | portal session | Cancel an own future appointment (late cancellation inside the cut-off). |
| GET | `/portal/results` | `portal.results` | portal session | Authorised results after portal_settings.result_delay_hours; held sub-categories (histopathology, cytology) left out (audited view). |
| GET | `/portal/medications` | `portal.medications` | portal session | Active medicines (audited view). |
| GET | `/portal/bills` | `portal.bills` | portal session | Bills with due amounts (audited view). |
| POST | `/portal/bills/<int:bid>/pay` | `portal.pay` | portal session | Self-pay balance → a Pending payment link (mada / Apple Pay / STC Pay) for the cashier until the gateway is connected; one pending per bill. |
| GET,POST | `/portal/profile` | `portal.profile` | portal session | Demographics (read-only) and password change for the account holder. |
| GET,POST | `/front-office/portal/` | `portaladmin.admin` | portal_admin (view; POST create) | P-1 staff: issue a one-time activation code (hashed, 72 h, ID checked in person; shown once on the page), list accounts, settings. |
| POST | `/front-office/portal/<int:aid>/status` | `portaladmin.admin_status` | portal_admin (edit) | Set an account Active / Locked / Closed with a reason (resets failed sign-ins). |
| POST | `/front-office/portal/settings` | `portaladmin.admin_settings` | portal_admin (edit) | Result release delay (0–720 h), sub-categories held for the doctor, online booking on / off. |
| GET | `/front-office/schedules` | `fo.schedules` | doctor_schedule (view) | FO-1 / FO-2 doctors with their session count; leave and closures ahead; add a block. |
| GET,POST | `/front-office/schedules/<int:did>` | `fo.schedule` | doctor_schedule (view; POST edit) | A doctor's weekly sessions (weekday, start / end, slot, kind Clinic / Telemedicine / Procedure, clinic, validity) and the next 7 days; an overlapping session on the same weekday is refused. |
| POST | `/front-office/schedules/session/<int:sid>/stop` | `fo.session_stop` | doctor_schedule (edit) | Stop a session (bookings already made stay). |
| GET | `/front-office/schedules/<int:did>/print` | `fo.week_print` | doctor_schedule (print) | Printable week of the doctor (audited). |
| POST | `/front-office/blocks` | `fo.block_save` | doctor_schedule (edit) | Block a doctor (or every doctor: closure / public holiday) from … to with a reason; bookings inside are listed on Affected bookings. |
| POST | `/front-office/blocks/<int:bid>/remove` | `fo.block_remove` | doctor_schedule (edit) | Remove a block (slots open again). |
| GET | `/front-office/affected` | `fo.affected` | doctor_schedule (view) | Scheduled future bookings in blocked time (manual blocks or approved HR leave of the doctor's login). |
| POST | `/front-office/affected/<int:aid>/cancel` | `fo.affected_cancel` | doctor_schedule (edit) | Cancel as a hospital cancellation (never counts as the patient's no-show), optionally onto the waitlist as Urgent. |
| GET | `/front-office/waitlist` | `fo.waitlist` | appointment_waitlist (view) | FO-3 waitlist by status / doctor; entries a freed slot suits marked ★ (Urgent first, then oldest); Expired / lapsed offers computed on load. |
| POST | `/front-office/waitlist/new` | `fo.waitlist_new` | appointment_waitlist (create) | Add a patient (MRN, or name + mobile) for a doctor or clinic, date range, time of day, priority (Urgent needs the reason); one waiting entry per patient and doctor / clinic. |
| POST | `/front-office/waitlist/<int:wid>/offer` | `fo.waitlist_offer` | appointment_waitlist (edit) | Offer a free slot (held for frontdesk_settings.waitlist_hold_minutes). |
| POST | `/front-office/waitlist/<int:wid>/book` | `fo.waitlist_book` | appointment_waitlist (edit) + appointments (create) | Book the offered slot through the normal booking rules (slots, blocks, no-show block). |
| POST | `/front-office/waitlist/<int:wid>/remove` | `fo.waitlist_remove` | appointment_waitlist (edit) | Take an entry off the list with a reason. |
| POST | `/front-office/family/<int:pid>/add` | `fo.family_add` | patients (edit) | FO-4 link a relative by MRN (relation from the list, guarantor flag); no self-link or duplicate pair. |
| POST | `/front-office/family/link/<int:lid>/remove` | `fo.family_remove` | patients (edit) | Remove a family link (audited). |
| POST | `/front-office/family/link/<int:lid>/policy` | `fo.family_policy` | patients (edit) | Copy the insurance holder's valid policy to a dependant (spouse / child). |
| POST | `/front-office/identifiers/<int:pid>/add` | `fo.identifier_add` | patients (edit) | E2-3 the patient's number in an earlier system; found by the patient search. |
| POST | `/front-office/identifiers/link/<int:iid>/remove` | `fo.identifier_remove` | patients (edit) | Remove such a number (audited). |
| POST | `/front-office/restrict/<int:pid>` | `fo.restrict` | patients (restrict) | FO-5 set a record VIP / Confidential / not restricted, with a reason (audited old → new). |
| GET,POST | `/front-office/break-glass/<int:pid>` | `fo.break_glass` | signed in | Open a restricted record outside the care team: reason + note, logged (patient_access_breaks) for 8 hours. |
| GET | `/front-office/restricted-access` | `fo.access_report` | restricted_access (view) | Break-the-glass openings and views of restricted records by date; format=csv (formula-safe, audited). |
| GET | `/front-office/referrals` | `fo.referrals` | appointment_referrals (view) | FO-6 referrals with validity and bookings used. |
| POST | `/front-office/referrals/new` | `fo.referral_new` | appointment_referrals (create) | Internal (referring doctor) or external (facility, referral number, letter upload checked by content) referral; then the booking form with it. |
| POST | `/front-office/referrals/<int:rid>/cancel` | `fo.referral_cancel` | appointment_referrals (edit) | Cancel a referral with a reason. |
| GET | `/front-office/referrals/<int:rid>/letter` | `fo.referral_letter` | self-checked: appointments or emr_patients view, and the record may be opened | The referral letter (uploads.send). |
| GET,POST | `/front-office/no-shows` | `fo.noshows` | noshow_report (view; POST edit) | No-shows / late cancellations by doctor, patients blocked from booking, the rules (cut-off hours, limit, window, block days, waitlist hold); format=csv (audited). |
| POST | `/kiosk/start` | `kiosk.start` | kiosk (view) | Start kiosk mode on this browser: only kiosk pages open until ended. |
| GET | `/kiosk/` | `kiosk.home` | kiosk (view) | Kiosk: identify (MRN or Saudi ID / Iqama + date of birth), today's bookings, check in (60 min before – 30 min after). |
| POST | `/kiosk/identify` | `kiosk.identify` | kiosk (view) | Two-identifier lookup; 5 wrong tries pause 2 minutes (audited). |
| POST | `/kiosk/reset` | `kiosk.reset` | kiosk (view) | Clear the identified patient. |
| POST | `/kiosk/checkin/<int:aid>` | `kiosk.checkin` | kiosk (view) | Check in through the front desk's encounter rules (doctor's type, insurance if eligible else self pay). |
| GET | `/kiosk/token` | `kiosk.token` | kiosk (view) | Printed token; amount to pay at the cashier (self pay or patient share). |
| POST | `/kiosk/exit` | `kiosk.exit` | kiosk (view) | End kiosk mode – the starting staff member's password. |
| POST | `/front-office/no-shows/<int:pid>/lift` | `fo.noshow_override` | noshow_report (override) | Lift a patient's current no-show booking block with a reason (no_show_overrides). |
| GET | `/ivf/couples` | `ivf.index` | ivf_couples | IVF couples list (search couple no. / name / MRN; Active / Unlinked / All). |
| GET,POST | `/ivf/couples/new` | `ivf.create` | ivf_couples | Link a couple (create): `?patient_id=` / `female_id` / `male_id`, partner search `q`; POST female_id, male_id, married_since, notes. Female + Male, one active couple each. |
| GET,POST | `/ivf/couples/<int:cid>` | `ivf.view` | ivf_couples | Couple: both partners, couple visits; POST saves marriage date and notes (edit). |
| POST | `/ivf/couples/<int:cid>/unlink` | `ivf.unlink` | ivf_couples | Unlink with a reason (edit); refused while a couple visit is open. |
| GET | `/ivf/cycles/` | `ivfcycle.index` | ivf_cycles | Treatment cycles (open / by status / all; search cycle, couple, name, MRN). |
| GET,POST | `/ivf/cycles/new` | `ivfcycle.create` | ivf_cycles | Start a cycle for `couple_id` (create): type IVF / ICSI / IVF + ICSI / FET / IUI, doctor, protocol, LMP, start. One open cycle per couple; FET needs frozen embryos. |
| GET | `/ivf/cycles/<int:cid>` | `ivfcycle.view` | ivf_cycles | Cycle page: plan, monitoring, trigger, retrieval, embryology, transfer, outcome. |
| GET | `/ivf/cycles/expiring` | `ivfcycle.expiring_view` | ivf_cycles | Expiry reminders within `?days=` (default 30): signed consents ending (validity / storage years), donor screening, vials due for retest. |
| POST | `/ivf/cycles/<int:cid>/plan` | `ivfcycle.plan` | ivf_cycles | Save doctor, protocol, LMP, start, notes (edit). |
| POST | `/ivf/cycles/<int:cid>/payer` | `ivfcycle.payer` | ivf_cycles | Change the cycle's payer (edit): payer_type, insurance_id (female partner's valid policy); refused once charges are posted. |
| POST | `/ivf/cycles/<int:cid>/package` | `ivfcycle.package` | ivf_cycles | Put a billing package on the cycle (edit); changing it is refused once charges are posted. Posts what is due. |
| POST | `/ivf/cycles/<int:cid>/donors` | `ivfcycle.donors` | ivf_cycles | Choose / change the egg and sperm donor before retrieval / insemination (edit); new donors are checked (eligible, valid screening, use limit, vials). |
| POST | `/ivf/consents/cycle/<int:cid>/<kind>` | `ivfconsent.prepare_cycle` | ivf_cycles | Prepare a cycle consent (edit): kind of the cycle (treatment, retrieval, transfer + `embryos_max`, cryo + `storage_years`, donor_use, iui, fet); text copied with names filled in. |
| POST | `/ivf/consents/donor/<int:did>` | `ivfconsent.prepare_donor` | ivf_donors | Prepare the donor's consent (edit). |
| POST | `/ivf/consents/<int:xid>/sign` | `ivfconsent.sign` | ivf_cycles / ivf_donors | Record as signed (edit): signed_on, every signer ticked (`signed_female` / `signed_male` / `signed_donor`), witness, doctor_id, optional scan `file` (PDF / image). |
| POST | `/ivf/consents/<int:xid>/withdraw` | `ivfconsent.withdraw` | ivf_cycles / ivf_donors | Withdraw with a reason (edit); its step is refused again. |
| GET | `/ivf/consents/<int:xid>/print` | `ivfconsent.print_consent` | ivf_cycles / ivf_donors | Printable consent with signature lines (print / donors view; audited). |
| GET | `/ivf/consents/<int:xid>/file` | `ivfconsent.scan` | ivf_cycles / ivf_donors | The uploaded scan of the signed copy. |
| GET,POST | `/ivf/consent-forms/` | `ivfconsentforms.forms` | ivf_consent_forms | Consent form templates (one per kind). |
| GET,POST | `/ivf/consent-forms/<kind>` | `ivfconsentforms.forms` | ivf_consent_forms | Edit a form (edit): title, text with placeholders, required, active, `valid_days` (empty = no end); changing the text raises the version. |
| GET | `/ivf/donors/` | `ivfdonor.index` | ivf_donors | Donors (egg / sperm; filter type, status, blood group; search code, name, phone); uses and vials. |
| GET,POST | `/ivf/donors/new` | `ivfdonor.create` | ivf_donors | Register a donor (create): type, confidential identity, date of birth (18–55), characteristics, use limit. |
| GET,POST | `/ivf/donors/<int:did>` | `ivfdonor.view` | ivf_donors | Donor page (identity, eligibility, screening, vials, recipient cycles); `?edit=1` form; POST saves (edit). |
| POST | `/ivf/donors/<int:did>/test` | `ivfdonor.add_test` | ivf_donors | Record a screening test (edit); an abnormal result makes the donor not eligible. |
| POST | `/ivf/donors/<int:did>/status` | `ivfdonor.set_status` | ivf_donors | Status (edit): Eligible needs every listed test normal within 180 days (sets screening_valid_until); Not eligible / Retired need a reason. |
| POST | `/ivf/donors/<int:did>/samples` | `ivfdonor.add_samples` | ivf_donors | Store frozen sperm vials (edit): count, collection date, tank, canister, position, count / motility. |
| POST | `/ivf/donors/<int:did>/release` | `ivfdonor.release` | ivf_donors | Release quarantined vials (edit): quarantine over and every screening test repeated, normal, on / after `quarantine_until`. |
| POST | `/ivf/donors/sample/<int:sid>/discard` | `ivfdonor.discard_sample` | ivf_donors | Discard a frozen vial with a reason (edit). |
| GET,POST | `/ivf/packages/` | `ivfpkg.index` | ivf_packages | IVF packages list; POST adds one (create): name, cycle type, stage amounts (Start, Retrieval, Transfer, Freezing, Thaw; per embryo for the last two). |
| GET,POST | `/ivf/packages/<int:pid>` | `ivfpkg.index` | ivf_packages | Edit a package (edit); posted charges keep their amounts. |
| POST | `/ivf/cycles/<int:cid>/scan` | `ivfcycle.add_scan` | ivf_cycles | Monitoring visit (edit): date, day, E2 / LH / P4, endometrium, follicle sizes per ovary, medication; Planned → Stimulation. |
| POST | `/ivf/cycles/<int:cid>/scan/<int:sid>/delete` | `ivfcycle.delete_scan` | ivf_cycles | Remove a monitoring visit entered in error (edit, soft). |
| POST | `/ivf/cycles/<int:cid>/trigger` | `ivfcycle.trigger` | ivf_cycles | Trigger time and drug (edit; Stimulation, not FET). |
| POST | `/ivf/cycles/<int:cid>/retrieval` | `ivfcycle.retrieval` | ivf_cycles | Egg retrieval (edit): time, doctor, eggs, MII / MI / GV / degenerated, sperm source, count, motility; → Culture. |
| POST | `/ivf/cycles/<int:cid>/transfer` | `ivfcycle.transfer` | ivf_cycles | Embryo transfer of ticked culture embryos (1–3), or IUI insemination (edit); → Transferred. |
| POST | `/ivf/cycles/<int:cid>/outcome` | `ivfcycle.outcome` | ivf_cycles | Pregnancy test (date, beta hCG, result), clinical pregnancy, sacs; `complete` → Completed (edit). |
| POST | `/ivf/cycles/<int:cid>/close` | `ivfcycle.close_no_transfer` | ivf_cycles | Close without a transfer with a reason (edit; no embryo left in culture). |
| POST | `/ivf/cycles/<int:cid>/cancel` | `ivfcycle.cancel` | ivf_cycles | Cancel before retrieval / thaw with a reason (cancel). |
| GET | `/ivf/cycles/<int:cid>/print` | `ivfcycle.print_cycle` | ivf_cycles | A4 cycle summary (print, audited). |
| GET | `/ivf/embryology/` | `embryology.cryo` | ivf_embryology | Cryo storage: frozen embryos by tank / canister / position (search, tank filter). |
| POST | `/ivf/embryology/cycle/<int:cid>/embryos` | `embryology.add_embryos` | ivf_embryology | Add N embryos after retrieval (edit): IVF / ICSI, Day 1; at most the eggs retrieved (ICSI: MII). |
| POST | `/ivf/embryology/embryo/<int:eid>` | `embryology.save_embryo` | ivf_embryology | Grade a culture embryo (Day 1 / 3 / 5, notes) and optionally end it: Frozen (device, tank, canister, position, `witness_id` not the user), Discarded (reason), Arrested (edit). |
| POST | `/ivf/embryology/cycle/<int:cid>/thaw` | `embryology.thaw` | ivf_embryology | FET: thaw ticked frozen embryos of the couple into this cycle (edit), with `witness_id` (not the user). |
| GET | `/dental/patient/<int:pid>` | `dental.chart` | emr_patients | Dental chart (FDI odontogram, `?eid=` visit, `?primary=1` primary teeth): quick selections, diagnoses, treatment plan with estimates, history. |
| POST | `/dental/patient/<int:pid>/entry` | `dental.add_entry` | emr_patients | Add for the selected teeth (consult): `tooth` (list), `surface` (M/O/D/B/L), `diagnosis_id` and / or `treatment_id`, notes, `eid` (editable visit). |
| POST | `/dental/entry/<int:xid>/done` | `dental.done` | emr_patients | Planned treatment done on the visit (consult): orders its service, qty = teeth for per-tooth treatments. |
| POST | `/dental/entry/<int:xid>/close` | `dental.close` | emr_patients | Resolve a diagnosis, or cancel a planned treatment with a reason (consult). |
| POST | `/dental/patient/<int:pid>/images` | `dental.add_image` | emr_patients | Upload an X-ray / photo (consult, editable visit `eid`): kind (list `dental_image_type`), teeth, taken_on, file (JPG / PNG / WEBP / PDF), notes. |
| GET | `/dental/image/<int:iid>` | `dental.image` | emr_patients | Serve a dental image file. |
| POST | `/dental/image/<int:iid>/delete` | `dental.delete_image` | emr_patients | Remove an image entered in error (consult; soft delete). |
| GET,POST | `/dental/patient/<int:pid>/perio` | `dental.perio` | emr_patients | Periodontal chart: exams with summary and comparison (`?exam=`, `?new=1` form); POST (consult, editable visit `eid`): `pd_<tooth>_<site>` / `gm_…` (sites 1–6 MB B DB DL L ML), `bop_…` / `pl_…` ticks, `mob_<tooth>`, `fur_<tooth>`, notes. |
| GET | `/dental/patient/<int:pid>/plan` | `dental.plan_print` | emr_patients | Treatment plan and estimate print (audited). |
| POST | `/dental/lab/new/<int:pid>` | `dlabdoc.create` | emr_patients | Lab prescription (consult): `eid`, `entry_id` (lab-work treatment) and / or `teeth`, work_type, material, shade, impression, `items` sent, priority, due_date, instructions. |
| POST | `/dental/lab/<int:oid>/tryin/<int:tid>` | `dlabdoc.tryin_result` | emr_patients | Doctor's try-in result (consult): Approved / Adjust / Remake (+ note). |
| POST | `/dental/lab/<int:oid>/fitted` | `dlabdoc.fitted` | emr_patients | Finished work: `outcome` fitted (closes) or back (with note, to the lab). |
| POST | `/dental/lab/<int:oid>/resend` | `dlabdoc.resend` | emr_patients | Send a returned case again (consult). |
| POST | `/dental/lab/<int:oid>/cancel` | `dlabdoc.cancel` | emr_patients | Cancel before work starts, with a reason (consult). |
| GET | `/service/ivf-lab/` | `ivflab.worklist` | ivflab | IVF Lab board: egg collections due (trigger + 36 h), sperm samples to prepare, eggs to inseminate, embryos in culture by day / transfers. |
| GET | `/service/ivf-lab/<int:cid>` | `ivflab.sheet` | ivflab | Lab sheet of a cycle: sperm samples, egg collection, inseminations, embryos, transfer. |
| POST | `/service/ivf-lab/<int:cid>/sperm` | `ivflab.sperm` | ivflab | Sperm sample (edit): source (fresh / frozen / surgical / donor vial + `donor_sample_id`), collected_at, abstinence, volume, concentration, motility, morphology, prep_method, post-prep values, `witness_id` (not the user). |
| POST | `/service/ivf-lab/<int:cid>/collection` | `ivflab.collection` | ivflab | Egg collection (edit): the cycle's retrieval fields + `room`, `witness_id`; embryologist = user. |
| POST | `/service/ivf-lab/<int:cid>/insemination` | `ivflab.insemination` | ivflab | Insemination (edit): sperm_sample_id, inseminated_at, ivf_count, icsi_count (≤ MII), witness_id; creates the embryos. |
| POST | `/service/ivf-lab/<int:cid>/transfer` | `ivflab.transfer` | ivflab | Embryo transfer / IUI (edit): the cycle's transfer fields + `room`, `witness_id`. |
| POST | `/service/ivf-lab/<int:cid>/book` | `ivflab.book` | ivflab | Book a procedure room (edit): kind (Egg collection / Embryo transfer / IUI, by cycle type), room, start_at, minutes (10–240), notes; no past, no overlap in the room, one open booking per step. |
| POST | `/service/ivf-lab/booking/<int:bid>/cancel` | `ivflab.cancel_booking` | ivflab | Cancel an open booking with a reason (edit). |
| GET | `/service/ivf-lab/rooms` | `ivflab.rooms` | ivflab | Procedure-room schedule for `?date=` (each room's bookings). |
| GET | `/service/dental-lab/` | `dlab.worklist` | dlab_orders | Dental Lab cases by status (open / each status, counts), search; urgent first, by promised date. |
| GET | `/service/dental-lab/<int:oid>` | `dlab.case` | dlab_orders | Case: prescription, timeline, next step, technicians, try-ins. |
| POST | `/service/dental-lab/<int:oid>/receive` | `dlab.receive` | dlab_orders | Receive the order (edit): `items` that arrived (missing ones noted), note. |
| POST | `/service/dental-lab/<int:oid>/return` | `dlab.return_case` | dlab_orders | Return to the doctor with a reason (edit). |
| POST | `/service/dental-lab/<int:oid>/acknowledge` | `dlab.acknowledge` | dlab_orders | Acknowledge with `promised_date` and `lab` (`in-house` or a vendor id) (edit); sets units and the expected cost from the rate card. |
| POST | `/service/dental-lab/<int:oid>/send-out` | `dlab.send_out` | dlab_orders | External case: sent to the external lab (edit), note. |
| POST | `/service/dental-lab/<int:oid>/receive-back` | `dlab.receive_back` | dlab_orders | External case: finished work back with `actual_cost` (edit); last try-in must be approved. |
| GET,POST | `/service/dental-lab/rates` | `dlab.rates` | dlab_orders | Rate card (view; POST edit): vendor_id (empty = in-house), work_type, material (empty = any), rate, per_unit, active; `?id=` edits. |
| GET | `/service/dental-lab/costs` | `dlab.costs` | dlab_orders | Lab costs of cases sent in `?from=` / `?to=`: per lab expected vs actual, case list. |
| POST | `/service/dental-lab/<int:oid>/assign` | `dlab.assign` | dlab_orders | Assign a `task` to one or more `technician_id` (edit); → In progress. |
| POST | `/service/dental-lab/task/<int:aid>/done` | `dlab.task_done` | dlab_work | Mark a task done (own task, or any with dlab_orders edit). |
| POST | `/service/dental-lab/<int:oid>/tryin` | `dlab.send_tryin` | dlab_orders | Send for try-in (edit): stage, note. |
| POST | `/service/dental-lab/<int:oid>/dispatch` | `dlab.dispatch` | dlab_orders | Send the finished work to the doctor (edit): last try-in approved, every task done (external: received back); in-house optional `actual_cost`. |
| GET | `/service/dental-lab/my-work` | `dlab.my_work` | dlab_work | The signed-in technician's tasks. |
| GET | `/service/dental-lab/<int:oid>/print` | `dlab.print_order` | emr_patients print / dlab_orders | Lab prescription print (audited). |
| GET,POST | `/master/dental/` | `dentalmaster.setup` | dental_master | Dental Setup: `kind` diagnosis / treatment, `id` to edit; diagnoses (name, ICD-10), treatments (billed service, per tooth, lab work, marks missing). |
| GET | `/billing/` | `billing.index` | billing | Index |
| GET | `/billing/<int:bid>` | `billing.view` | billing | View |
| POST | `/billing/<int:bid>/cancel` | `billing.cancel_view` | billing | Cancel view |
| POST | `/billing/<int:bid>/discount` | `billing.discount` | billing | Discount |
| POST | `/billing/<int:bid>/pay` | `billing.pay` | billing | Pay |
| GET | `/billing/<int:bid>/print` | `billing.print_bill` | billing | Print bill (with the tax invoice / credit note block, Arabic labels, VAT per category, QR data) |
| POST | `/billing/<int:bid>/einvoice` | `billing.einvoice_issue` | billing | Issue the bill as a ZATCA tax invoice (edit): `kind` Simplified / Standard (`buyer_name`, `buyer_vat` 15 digits 3…3, `buyer_address`); `portion` Patient (share, Simplified) or Insurer (share, Standard) for split invoicing; refused when off, already invoiced, cancelled, an IP account before clearance, an IVF bill of an open cycle, or a Saudi citizen without a Saudi National ID |
| POST | `/billing/<int:bid>/einvoice/credit` | `billing.einvoice_credit` | billing (edit) | A partial or full credit note (`amount`, `reason`) against the bill's live tax invoice |
| GET | `/billing/einvoice/<int:eid>.xml` | `billing.einvoice_xml` | billing | The invoice / credit note XML (download, audited) |
| POST | `/billing/einvoice/<int:eid>/submit` | `billing.einvoice_submit` | billing (edit) | Submit the issued invoice to ZATCA (reporting / clearance) once onboarding is complete; the attempt is logged |
| POST | `/billing/<int:bid>/payment-link` | `billing.payment_link` | billing (edit) | Record an online payment link (mada / Apple Pay / STC Pay) with its patient message; a payment on the bill closes it |
| POST | `/billing/payment-link/<int:lid>/cancel` | `billing.payment_link_cancel` | billing (edit) | Cancel a pending payment link |
| GET,POST | `/billing/new` | `billing.new` | billing | New invoice for ordered services: pick the patient, tick the unbilled services, save. |
| POST | `/billing/cancellations/bill/<int:bid>/line` | `billcancel.cancel_line` | billing (cancel) | Cancel one line of an outpatient services / consultation / pharmacy bill (reason list, refund mode); above the approval limit or on an earlier day's bill it waits for a supervisor unless the user has billing:approve (BC). |
| GET, POST | `/billing/cancellations/` | `billcancel.index` | billing (view; approve to decide) | Pending line cancellations (approve / reject, not by the requester) and the cancellations & refunds report (period, reasons; ?format=csv audited). |
| POST | `/billing/cancellations/limit` | `billcancel.set_limit` | billing (approve) | Refund approval limit (compliance_settings.refund_approval_limit). |
| GET, POST | `/billing/cashier/` | `cashier.index` | cashier_shifts (view; create to open / submit; approve to receive / return) | Cashier shift: open with a float, totals per mode, close with cash counted (variance note) and submit; finance receives or returns (CS). |
| GET | `/billing/cashier/<int:sid>` | `cashier.view` | cashier_shifts (view; own shift or approve) | Shift report (Z-report): totals per mode, payments and refunds, method changes; ?print=1 (audited). |
| POST | `/billing/cashier/payment/<int:pid>/mode` | `cashier.change_mode` | cashier_shifts (edit) | Change a payment's method with a reason (not after finance received its shift, not an insurer remittance). |
| GET | `/billing/receipts/<int:pid>` | `receipts.receipt` | billing (view) | Payment receipt (RCT…) or refund voucher (RFV…) print, bilingual; a reprint is marked COPY (audited) (FA1). |
| GET, POST | `/billing/receipts/discount-authority` | `receipts.authority` | billing (approve) | Discount authority per user (maximum % / amount per bill), authority required switch, cash refund limit (FA1). |
| GET | `/billing/advances/` | `advances.index` | billing (view) | Patient advances: open by MRN, patients with a balance, refunds waiting for approval (FA2). |
| GET, POST | `/billing/advances/patient/<int:pid>` | `advances.patient` | billing (view; create to receive, edit to apply, cancel to refund) | A patient's advances: receive (ADV…), apply to unpaid bills (payment mode Advance), refund the unused balance (approval above the limit). |
| POST | `/billing/advances/refund/<int:aid>` | `advances.decide` | billing (approve) | Approve (not the requester) or reject a pending advance refund. |
| GET | `/billing/advances/receipt/<int:aid>` | `advances.receipt` | billing (view) | Advance receipt / refund voucher print, bilingual, COPY on reprint (audited). |
| GET, POST | `/billing/corporate/` | `corporate.index` | corporate_accounts (view; create to add) | Corporate credit accounts with open balance; add an account (code, VAT / CR, credit limit, credit days) (FA3). |
| GET, POST | `/billing/corporate/<int:cid>` | `corporate.view` | corporate_accounts (view; edit / create to change) | Account: ageing, edit (limit, days, hold), bills not on a statement, issue a statement (CST…), record a payment allocated oldest first (payer Company). |
| GET | `/billing/corporate/statement/<int:sid>` | `corporate.statement` | corporate_accounts (view) | Statement of account print (audited). |
| GET, POST | `/finance/reconciliation/` | `recon.index` | finance_recon (view; create to record; approve for bank accounts / credited) | Card terminal settlements (bank amount + fee vs system card takings of the day; variance note) and bank deposits of received cashier shifts (DEP…), confirmed credited with the bank reference (FA4). |
| GET, POST | `/finance/petty-cash/` | `pettycash.index` | petty_cash (view; approve to set up a fund) | Petty cash funds (custodian, imprest, single-voucher limit, cash in hand) and replenishment claims waiting (FA5). |
| GET, POST | `/finance/petty-cash/<int:fid>` | `pettycash.view` | petty_cash (view: custodian or approve; create for vouchers; approve to decide / pay) | A fund: vouchers (PCV…, receipt number required, above the limit approved by another person), replenishment claim (PCR…) paid or returned by finance (not the custodian), cash counts with difference note. |
| GET, POST | `/finance/ledger/accounts` | `gl.accounts` | gl_accounts (view; edit to add / deactivate) | Chart of accounts (starter hospital chart with Arabic names; headings and posting accounts) and cost centres (GL1). |
| GET, POST | `/finance/ledger/journals` | `gl.journals` | gl_journals (view; create to save a draft) | Journal vouchers list by status; new balanced voucher (JV…) saved as a draft. |
| GET, POST | `/finance/ledger/journal/<int:jid>` | `gl.journal` | gl_journals (view; approve to post / reverse; author or approver to cancel a draft) | Voucher: post (another user, open period), cancel a draft, reverse a posted voucher by a new posted voucher. |
| GET | `/finance/ledger/ledger/<int:aid>` | `gl.ledger` | gl_reports (view) | Account ledger for a period with opening and running balance (posted entries). |
| GET | `/finance/ledger/trial-balance` | `gl.trial_balance` | gl_reports (view) | Trial balance for a period: opening, debits, credits, closing debit / credit balances. |
| GET, POST | `/finance/ledger/periods` | `gl.periods` | gl_journals (view; approve to close / reopen) | Monthly fiscal periods: close (no drafts left) / reopen. |
| GET, POST | `/finance/ledger/postings` | `gl.postings` | gl_journals (view; approve to run / change rules) | Automatic postings (GL2): run *Post pending documents* (sweep), posting rules (rule → account), documents needing attention. |
| GET, POST | `/finance/ledger/bank-reconciliation` | `gl.bank_rec` | gl_journals (view; approve to save) | Bank reconciliation of a ledger cash / bank account: tick the lines on the statement, statement balance vs cleared balance (difference needs a note), history (GL3). |
| GET | `/finance/statements/income` | `glreports.income` | gl_reports (view) | Income statement for a period, optionally one cost centre (GL4). |
| GET | `/finance/statements/balance-sheet` | `glreports.balance` | gl_reports (view) | Balance sheet at a date with the profit not yet closed to retained earnings; balance check. |
| GET | `/finance/statements/vat-return` | `glreports.vat` | gl_reports (view) | ZATCA VAT return boxes 1–13 for a period from the bills, supplier invoices and petty cash receipts, with the ledger VAT accounts as a check (audited view). |
| GET,POST | `/finance/x/eos` | `glx.eos` | gl_journals (view; calculate create, approve approve) | Monthly end-of-service provision: full award per active employee (art. 84) at month end; approved by another person; posted by the sweep (source eos_provision: expense 5200 / liability 2600 for the change). |
| GET,POST | `/finance/x/budgets` | `glx.budgets` | gl_reports (view; POST gl_accounts:edit) | Budgets per account / cost centre (annual spread or 12 months) and budget vs actual with variance and over-budget flag. |
| GET | `/hr/` | `hr.index` | hr_staff (view) | Staff file: employees (from Personnel) with HR status, documents / contracts ending within 60 days, search (HR1). |
| GET, POST | `/hr/staff/<int:uid>` | `hr.staff` | hr_staff (view; edit to change) | An employee's HR details (ID / Iqama check, IBAN, GOSI track, contract), salary history, annual leave balance and adjustments. |
| GET, POST | `/hr/my-leave` | `hr.my_leave` | signed in | Own leave requests (type, dates, overlap and balance checks), cancel a pending one, annual balance. |
| GET, POST | `/hr/my-team` | `hr.my_team` | signed in (line manager level of the approvals engine) | Leave requests waiting for me as line manager (approve / reject with reason), my team and who is on leave. |
| GET,POST | `/hr/attendance/` | `hratt.index` | hr_attendance (view; POST edit) | HRA weekly roster grid; roster staff for dates / weekdays / shift or rest day; a 7th working day in a row needs an approver's reason (art. 104); day / week limits flagged (art. 98, Ramadan for Muslims). |
| GET,POST | `/hr/attendance/shifts` | `hratt.shifts` | hr_attendance (view; POST edit) | HRA shift types (> 5 h needs a ≥ 30 min break, art. 101) and settings (grace, minimum overtime, Ramadan dates). |
| GET,POST | `/hr/attendance/holidays` | `hratt.holidays` | hr_attendance (view; POST edit) | HRA official holidays; optional hospital-wide clinic block (schedule_blocks). |
| POST | `/hr/attendance/holidays/<day>/delete` | `hratt.holiday_delete` | hr_attendance (edit) | Remove a holiday. |
| GET | `/hr/attendance/records` | `hratt.records` | hr_attendance (view) | Attendance of a day: shift, in / out, late, worked, overtime, absent / leave; overtime waiting for approval. |
| POST | `/hr/attendance/correct` | `hratt.correct` | hr_attendance (edit) | Manual correction with a reason (never one's own record). |
| GET,POST | `/hr/attendance/my` | `hratt.my` | signed in | My attendance: this week's roster, clock in / out, own records. |
| GET | `/hr/attendance/team` | `hratt.team` | signed in | Line manager: reports' overtime waiting for a decision. |
| POST | `/hr/attendance/overtime/<int:aid>` | `hratt.overtime` | signed in (line manager or hr_attendance:approve) | Approve / reject overtime (reject needs a note; never one's own). |
| GET | `/m/` | `m.home` | signed in | Staff mobile home: links by role. |
| GET | `/m/nurse` | `m.nurse` | nursing_mar (view) | Phone: my assigned patients (else the station's) with doses due / overdue and latest EWS. |
| GET | `/m/nurse/<int:aid>` | `m.nurse_patient` | nursing_mar (view) | Phone: a patient's doses due, recorded through mar.record (returns here via next=/m/…). |
| GET | `/m/doctor` | `m.doctor` | emr_patients (view) | Phone: the doctor's inpatients and today's outpatients. |
| GET | `/m/doctor/patient/<int:pid>` | `m.doctor_patient` | emr_patients (view) | Phone: allergies, latest authorised results (flagged values), active medicines, recent notes. |
| GET, POST | `/hr/leave` | `hr.leave` | hr_leave (view; create to record; approve to decide / edit types) | Requests waiting (approved by another person), record leave for an employee, on leave now, leave types. |
| GET, POST | `/hr/workforce/` | `hrplan.index` | hr_budget (view; create for positions / budgets; approve as Finance) | Workforce plan for a year: posts, filled, vacant, approved budget vs committed cost (salaries × 12 + employer GOSI), Saudization by department; positions; department budgets through the approvals engine (HR → Finance) (HR2). |
| GET, POST | `/hr/recruitment/` | `hrrec.index` | hr_recruit (view; create for a requisition) | Requisitions (REQ…) by status; new requisition for a position (vacancy check, new post needs Finance) (HR3). |
| GET, POST | `/hr/recruitment/req/<int:rid>` | `hrrec.requisition` | hr_recruit (view; approvers by the approvals engine; create for candidates / close) | Requisition: budget check, approvals (line manager → HR → Finance), candidates. |
| GET, POST | `/hr/recruitment/candidate/<int:cid>` | `hrrec.candidate` | hr_recruit (view; create for steps; approvers for the offer) | Candidate: shortlist / not selected, interviews with panel scores, offer (range check, probation ≤ 180, HR → Finance), accepted / declined, onboarding checklist, create the employee. |
| GET, POST | `/hr/recruitment/my-interviews` | `hrrec.my_interviews` | signed in (panel members) | Interviews I sit on; scorecard 1–5 per criterion with recommendation. |
| GET, POST | `/hr/payroll/` | `hrpay.index` | hr_payroll (view; create to calculate / request loans) | Payroll runs by month (calculate); loans and salary advances with approvals and payout (HR4). |
| GET, POST | `/hr/payroll/run/<int:rid>` | `hrpay.run` | hr_payroll (view; create to edit / submit; approvers by the engine; approve to mark paid) | A month's payslips: overtime / other lines while draft, recalculate, approvals HR → Finance, paid (loan balances reduced). |
| GET | `/hr/payroll/run/<int:rid>/wps.csv` | `hrpay.wps` | hr_payroll (approve) | WPS / Mudad wage file of an approved payroll (ID, name, IBAN, basic, housing, other earnings, deductions, net; audited). |
| GET | `/hr/payroll/payslip/<int:sid>` | `hrpay.payslip` | hr_payroll (view) | Payslip print (audited). |
| GET | `/hr/payroll/my-payslips` | `hrpay.my_payslips` | signed in | Own payslips of approved / paid payrolls (`?slip=` prints one). |
| POST | `/hr/payroll/loans` | `hrpay.loans` | hr_payroll (view; create to request; approvers by the engine; approve to pay out) | Employee loan / salary advance: request, approvals line manager → HR → Finance, paid out. |
| GET, POST | `/hr/performance/` | `hrperf.index` | hr_perf (view; create for cycles / training / letters; approve for probation, discipline, closing) | Appraisal cycles, probation due and recommendations, training / CME and expiring certificates, disciplinary actions, letter requests (HR5). |
| GET, POST | `/hr/performance/my-hr` | `hrperf.my_hr` | signed in | Rate my team's appraisals, recommend on probation (line managers); acknowledge my appraisal / disciplinary actions; my training and CME points; request letters. |
| GET | `/hr/performance/letter/<int:lid>` | `hrperf.letter` | own issued letter or hr_perf (view) | Bilingual letter print (salary certificate with the salary in force, employment / experience letter; audited). |
| GET, POST | `/hr/separation/` | `hrexit.index` | hr_exit (view; create to start) | Separations; new one (notice check Art. 75, end of probation within probation) (HR6). |
| POST | `/hr/separation/resign` | `hrexit.resign` | signed in | Hand in my own resignation (from My HR). |
| GET, POST | `/hr/separation/<int:sid>` | `hrexit.view` | hr_exit (view; approvers by the engine; create for clearance / interview / settlement; hr_payroll approve to approve / pay the settlement) | Approvals line manager → HR, clearance checklist, exit interview, end-of-service award (Art. 84 / 85) and final settlement; paid → employee deactivated. |
| GET, POST | `/service/lab/qc/` | `labqc.index` | lab_qc (view; approve for settings) | QC status per parameter with control lots (now / last run), settings: QC validity hours, STAT / routine TAT targets (LQC). |
| GET, POST | `/service/lab/qc/parameter/<int:pid>` | `labqc.parameter` | lab_qc (view; create for runs / corrective action; approve for control lots) | Control lots per level, QC run with Westgard rules, Levey-Jennings chart per level, runs and corrective actions. |
| GET, POST | `/service/lab/qc/eqa` | `labqc.eqa` | lab_qc (view; create to record; approve to investigate) | External quality assessment results (SDI or range → acceptable / unacceptable), investigation, acceptable rate. |
| GET | `/service/lab/qc/turnaround` | `labqc.turnaround` | lab_qc (view) | Lab turnaround per test: accepted → authorised median, 90th percentile, % within the STAT / routine target. |
| GET | `/encounters/` | `encounters.index` | encounters | Index |
| GET | `/encounters/<int:eid>` | `encounters.view` | encounters | View |
| POST | `/encounters/<int:eid>/cancel` | `encounters.cancel_view` | encounters | Cancel view |
| POST | `/encounters/<int:eid>/close` | `encounters.close_view` | encounters | Close view |
| POST | `/encounters/<int:eid>/doctor-note` | `encounters.save_doctor_note` | encounters | Front office's note to the doctor (optional); shown on the EMR patient list and chart. |
| GET,POST | `/encounters/<int:eid>/edit` | `encounters.edit` | encounters | Edit |
| GET | `/encounters/<int:eid>/orders-print` | `encounters.print_orders` | encounters | The visit's service orders, printed by the front office after the doctor completes the note. |
| GET | `/encounters/<int:eid>/print` | `encounters.print_slip` | encounters | Print slip |
| GET | `/encounters/<int:eid>/prescription-print` | `encounters.print_prescription` | encounters | The visit's prescription, printed by the front office after the doctor completes the note. |
| GET,POST | `/encounters/new` | `encounters.create` | encounters | New encounter: from an appointment (?appointment_id=, checks it in) or a walk-in (?patient_id=); `chief_complaint` is the *Reason for visit* (pre-filled from the appointment, shown to the doctor only). |
| GET | `/encounters/patient-search` | `encounters.patient_search` | encounters | Patient search |
| GET | `/encounters/token-display` | `encounters.token_display` | encounters | Waiting-area screen: the token each doctor called last, refreshed every few seconds. |
| GET | `/front-office/` | `dashboard.front_office` | fo_dashboard | Front Office → Dashboard: today's appointments and counts. |
| GET | `/lab/reports` | `lab.reports` | lab_reports | Visits with authorised lab results, to print for the patient. |
| GET | `/lab/reports/<int:eid>/print` | `lab.report_print` | lab_reports | Report print |
| GET | `/patients/` | `patients.index` | patients | Index (a merged duplicate's MRN finds the record kept) |
| GET,POST | `/patients/merge/` | `merge.page` | patient_merge | Compare two records (`?keep=` / `?dup=` ids or `keep_mrn` / `dup_mrn`) with the rows that will move and any refusal; POST (merge): keep, dup, reason, confirm=1 – moves every patient row (`merge.MOVE`), fills blanks, closes the duplicate, logs `patient_merges`. |
| POST | `/patients/merge/<int:mid>/undo` | `merge.undo` | patient_merge (merge) | Undo a logged merge (`reason`): the moved rows go back to the duplicate and its record reopens; fields filled on the kept record stay filled. |
| GET | `/patients/<int:pid>` | `patients.view` | patients | View (with the Nafath verification requests) |
| POST | `/patients/<int:pid>/nafath` | `patients.nafath_request` | patients (edit) | Open a Nafath identity verification request (`purpose`) |
| POST | `/patients/nafath/<int:rid>/outcome` | `patients.nafath_outcome` | patients (edit) | Record the Nafath outcome (Verified / Rejected / Expired) until the SSO integration is live |
| POST | `/patients/<int:pid>/delete` | `patients.delete` | patients | Soft delete: the record, its appointments and photo stay in the database with |
| GET,POST | `/patients/<int:pid>/edit` | `patients.edit` | patients | Edit |
| GET | `/patients/<int:pid>/photo` | `patients.photo` | patients | Photo |
| GET | `/patients/<int:pid>/print` | `patients.print_card` | patients | Printable registration sheet. |
| GET,POST | `/patients/new` | `patients.create` | patients | Create |

#### Obstetrics (ANC)

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/obstetrics/` | `obstetrics.index` | anc | Pregnancy episodes (Active / Closed / All; search patient name, MRN or phone). |
| GET | `/obstetrics/find-patient` | `obstetrics.find_patient` | anc | Find a patient by name, MRN or phone before starting an episode. |
| GET | `/obstetrics/patient/<int:patient_id>` | `obstetrics.patient_page` | anc | Patient's active and previous pregnancy episodes. |
| GET,POST | `/obstetrics/patient/<int:patient_id>/new` | `obstetrics.new_pregnancy` | anc | Start an episode (create): LMP, EDD (280 days from LMP when blank), gravida / para / abortus / living, notes. One active episode per patient. |
| GET | `/obstetrics/pregnancy/<int:pid>` | `obstetrics.pregnancy_view` | anc | Episode details and antenatal visits. |
| GET,POST | `/obstetrics/pregnancy/<int:pid>/edit` | `obstetrics.pregnancy_edit` | anc | Edit episode dates, obstetric history and notes (edit). |
| POST | `/obstetrics/pregnancy/<int:pid>/close` | `obstetrics.pregnancy_close` | anc | Close an active episode (edit) with a structured outcome – miscarriage (complete / incomplete / missed), ectopic, molar, transferred care, other –, date, management and reason (M3-3). |
| GET,POST | `/obstetrics/pregnancy/<int:pid>/visit/new` | `obstetrics.visit_new` | anc | Record an ANC visit (create): date, gestational age (derived from LMP when blank), weight, BP, fundal height, fetal heart, complaints, plan, next visit. |
| GET,POST | `/obstetrics/visit/<int:vid>/edit` | `obstetrics.visit_edit` | anc | Edit an ANC visit of an active episode (edit). |
| GET | `/obstetrics/pregnancy/<int:pid>/print` | `obstetrics.pregnancy_print` | anc | Printable antenatal record with its visits (print, audited). |
| POST | `/obstetrics/pregnancy/<int:pid>/risk` | `obstetrics.risk_save` | anc (edit) | Record a risk assessment (ticked factors, other, note); the latest counts, earlier ones kept (M2). |
| POST | `/obstetrics/pregnancy/<int:pid>/investigations` | `obstetrics.order_tests` | anc (create) + emr_patients (consult) | Order the ticked antenatal tests on the patient's open visit through the EMR order engine; linked in `ob_investigations` (M2). |
| GET, POST | `/obstetrics/test-schedule` | `obstetrics.test_schedule` | anc (view; edit to save) | Antenatal test schedule: name, gestational window, mapped Service Master service, active (M2). |
| POST | `/obstetrics/pregnancy/<int:pid>/mtp` | `obstetrics.mtp_request` | anc (edit) | Ask the medical committee for an MTP: gestation (days), indication allowed at that gestation (Art. 22), clinical summary; one open request (M3-3). |
| POST | `/obstetrics/mtp/<int:mid>/decide` | `obstetrics.mtp_decide` | anc (approve) | Record the committee decision (≥ 3 members with specialty, decision date, director / designee; not the requester); approval re-checks the gestation rule (M3-3). |
| POST | `/obstetrics/mtp/<int:mid>/consent` | `obstetrics.mtp_consent` | anc (edit) | Record the woman's and the husband's / guardian's consent after approval (M3-3). |
| POST | `/obstetrics/mtp/<int:mid>/perform` | `obstetrics.mtp_perform` | anc (edit) | Record the termination (method); needs approval, both consents and the gestation still in the approved band; closes the pregnancy 'Termination (MTP)' (M3-3). |
| POST | `/obstetrics/mtp/<int:mid>/cancel` | `obstetrics.mtp_cancel` | anc (edit) | Cancel an open MTP request with a reason (M3-3). |
| GET | `/obstetrics/mtp/<int:mid>/print` | `obstetrics.mtp_print` | anc (print) | Medical committee report with signature lines (audited) (M3-3). |
| GET | `/obstetrics/labour/` | `labour.index` | labour | Labour board by status (In labour / Delivered / Transferred / Cancelled): latest dilatation, last observation, Labour Care Guide alerts (M3-1). |
| GET, POST | `/obstetrics/labour/start` | `labour.start` | labour (create) | Find the mother; start labour on her active pregnancy (onset, membranes, rupture time, companion); links her current admission or open ER visit (M3-1). |
| GET | `/obstetrics/labour/<int:lid>` | `labour.view` | labour | Labour: details, cervicograph (SVG), Labour Care Guide observations with alerts, entry form (M3-1). |
| POST | `/obstetrics/labour/<int:lid>/entry` | `labour.add_entry` | labour (create) | Record a partograph observation (time in order, not in the future; ranges checked) (M3-1). |
| POST | `/obstetrics/labour/<int:lid>/end` | `labour.end` | labour (edit) | End a labour as Transferred or Cancelled with a reason (M3-1). |
| GET, POST | `/obstetrics/labour/<int:lid>/delivery` | `labour.delivery` | labour (create) | Record the delivery (mode, indication, placenta, blood loss, perineum …) and its babies (`?babies=2` twins; sex, weight, APGAR components, outcome, stillbirth type); live births get a patient record; labour Delivered, pregnancy closed 'Delivered' (M3-2). |
| POST | `/obstetrics/labour/<int:lid>/baby/<int:bid>/death` | `labour.baby_death` | labour (edit) | Record a live-born baby's death within 28 days (time, cause; early ≤ 7 days / late) (M3-2). |
| GET | `/obstetrics/labour/<int:lid>/print` | `labour.print_record` | labour (print) | Labour record print: observations, cervicograph, delivery and babies (audited) (M3-2). |
| GET | `/obstetrics/labour/<int:lid>/baby/<int:bid>/notification` | `labour.birth_notification` | labour (print) | Bilingual hospital birth notification for one baby (audited) (M3-2). |
| GET | `/obstetrics/labour/<int:lid>/baby/<int:bid>/band` | `labour.baby_band` | labour (print) | Newborn identification band from the delivery (no admission): baby MRN barcode, birth date / time, sex, mother's name and MRN; infant 152 × 19 mm, 1–4 copies (audited). |
| GET, POST | `/obstetrics/labour/<int:lid>/baby/<int:bid>/refer` | `labour.baby_refer` | labour (create) | Newborn IP referral to Neonatal / Pediatrics (no admission, no consultation charge): a visit via `create_encounter(bill=False)` + `nb_referrals`; within 30 days of birth with the mother's valid policy, a dependent policy on the baby – covered services post to the baby's insurance account, the rest (and cash babies) are billed at the front office like OPD; one open visit at a time. |
| GET | `/obstetrics/postnatal/` | `postnatal.index` | postnatal | Mothers delivered in the last 49 days: next WHO contact (due / missed), danger signs at the last visit (M4). |
| GET | `/obstetrics/postnatal/delivery/<int:did>` | `postnatal.view` | postnatal | Postnatal page of a delivery: WHO contacts, mother's visits, each baby's checks, screening and vaccines (M4). |
| POST | `/obstetrics/postnatal/delivery/<int:did>/visit` | `postnatal.add_visit` | postnatal (create) | Record a mother's postnatal visit (vitals, uterus, lochia, wound, breastfeeding, EPDS, contraception, next visit) (M4). |
| POST | `/obstetrics/postnatal/delivery/<int:did>/baby/<int:bid>/check` | `postnatal.add_check` | postnatal (create) | Record a newborn check (weight, temperature, feeding, jaundice, cord, metabolic / hearing / CCHD screening, BCG / hepatitis B) (M4). |
| GET | `/obstetrics/postnatal/delivery/<int:did>/print` | `postnatal.print_record` | postnatal (print) | Postnatal record print (audited) (M4). |
| GET | `/nicu/` | `nicu.index` | nicu | NICU episodes by status: age, birth gestation / weight, respiratory support, last observation, alerts (N1). |
| GET, POST | `/nicu/admit` | `nicu.admit` | nicu (create) | Find the baby; start a NICU episode on the current ADT admission (reason, birth gestation / weight from the delivery or entered); not admitted → link to ADT (N1). |
| GET | `/nicu/<int:nid>` | `nicu.view` | nicu | NICU episode: flowsheet with neonatal alerts, entry form, links to the infant wristband and the admission (N1). |
| POST | `/nicu/<int:nid>/obs` | `nicu.add_obs` | nicu (create) | Record a flowsheet entry (vitals, glucose, respiratory support, feeds, fluids, urine, bilirubin, phototherapy) (N1). |
| POST | `/nicu/<int:nid>/end` | `nicu.end` | nicu (edit) | End the episode: Discharged / Transferred / Died with a note (N1). |
| POST | `/nicu/<int:nid>/growth` | `nicu.add_growth` | nicu (create) | Record weight / length / head circumference (date not before birth, not in the future) (N2). |
| POST | `/nicu/<int:nid>/screen` | `nicu.add_screen` | nicu (create) | Record a screening result (ROP eye exam, cranial ultrasound, hearing; finding required when abnormal / refer) (N2). |
| GET | `/nicu/<int:nid>/summary` | `nicu.summary` | nicu (print) | NICU discharge summary: birth details, course from the flowsheet, growth chart, screening, outcome (audited) (N2). |
| GET | `/icu/` | `icu.index` | icu (view) | ICU episodes by status (bed, support, devices, last entry, alerts) (I1). |
| GET, POST | `/icu/admit` | `icu.admit` | icu (create) | Start an ICU episode on the patient's current ADT admission (reason, source, weight); one active per patient (I1). |
| GET | `/icu/<int:iid>` | `icu.view` | icu (view) | ICU episode: flowsheet with computed alerts, devices with device days (I1). |
| POST | `/icu/<int:iid>/obs` | `icu.add_obs` | icu (create) | Flowsheet entry (vitals, GCS, RASS, CPOT, ventilation, ABG, vasopressor, glucose, in / out); MAP from BP when blank (I1). |
| POST | `/icu/<int:iid>/device` | `icu.add_device` | icu (create) | Record an invasive device (kind, site, insertion time) (I1). |
| POST | `/icu/<int:iid>/device/<int:did>/remove` | `icu.remove_device` | icu (create) | Record a device's removal (not before insertion) (I1). |
| POST | `/icu/<int:iid>/end` | `icu.end` | icu (edit) | End the episode (outcome + note); devices still in are removed at the end (I1). |
| GET, POST | `/icu/<int:iid>/apache` | `icu.apache` | icu (create) | APACHE II on admission: worst values of the first 24 h prefilled from the flowsheet, labs and chronic health entered; score computed; one per episode, editable (I2). |
| GET, POST | `/icu/<int:iid>/sofa` | `icu.sofa` | icu (create) | Daily SOFA (`?day=`, a day of the stay): prefilled from that day's flowsheet, labs entered; score and change from the previous day computed (I2). |
| GET | `/icu/<int:iid>/summary` | `icu.summary` | icu (print) | ICU discharge summary: reason, outcome, APACHE II / SOFA, course, ventilator and device days (audited) (I2). |

#### Purchase & Inventory

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/payables/consignment/` | `consign.index` | inv_consignment | Consignment stock used per vendor and period, stock held |
| GET,POST | `/payables/consignment/invoice` | `consign.invoice` | inv_consignment:create | Book the supplier invoice for the use (each use once) |
| GET | `/payables/invoices/` | `sinvoice.index` | inv_invoices | Index |
| GET | `/payables/invoices/<int:iid>` | `sinvoice.view` | inv_invoices | View |
| POST | `/payables/invoices/<int:iid>/cancel` | `sinvoice.cancel` | inv_invoices | Cancel |
| POST | `/payables/invoices/<int:iid>/decide` | `sinvoice.decide_view` | inv_invoices | Decide view |
| GET,POST | `/payables/invoices/new` | `sinvoice.new` | inv_invoices | New |
| GET | `/payables/payments/` | `spay.index` | inv_payments | Index |
| GET | `/payables/payments/<int:pid>/voucher` | `spay.voucher` | inv_payments | Voucher |
| GET,POST | `/payables/payments/invoice/<int:iid>` | `spay.pay` | inv_payments | Pay |
| GET | `/purchase/grn/` | `grn.index` | inv_grn | Index |
| GET | `/purchase/grn/<int:gid>` | `grn.view` | inv_grn | View |
| POST | `/purchase/grn/<int:gid>/cancel` | `grn.cancel` | inv_grn | Cancel |
| POST | `/purchase/grn/<int:gid>/decide` | `grn.decide_view` | inv_grn | Decide view |
| GET,POST | `/purchase/grn/<int:gid>/edit` | `grn.new` | inv_grn | New |
| GET | `/purchase/grn/<int:gid>/print` | `grn.print_grn` | inv_grn | Print grn |
| GET,POST | `/purchase/grn/new` | `grn.new` | inv_grn | New |
| GET | `/purchase/orders/` | `po.index` | inv_po | Index |
| GET | `/purchase/orders/<int:pid>` | `po.view` | inv_po | View |
| POST | `/purchase/orders/<int:pid>/cancel` | `po.cancel` | inv_po | Cancel |
| POST | `/purchase/orders/<int:pid>/decide` | `po.decide_view` | inv_po | Decide view |
| GET,POST | `/purchase/orders/<int:pid>/edit` | `po.edit` | inv_po | Edit |
| GET | `/purchase/orders/<int:pid>/print` | `po.print_po` | inv_po | Print po |
| GET,POST | `/purchase/orders/new` | `po.edit` | inv_po | Edit |
| GET | `/purchase/requests/` | `pr.index` | inv_pr | Index |
| GET | `/purchase/requests/<int:pid>` | `pr.view` | inv_pr | View |
| POST | `/purchase/requests/<int:pid>/cancel` | `pr.cancel` | inv_pr | Cancel |
| POST | `/purchase/requests/<int:pid>/decide` | `pr.decide_view` | inv_pr | Decide view |
| GET,POST | `/purchase/requests/<int:pid>/edit` | `pr.edit` | inv_pr | Edit |
| GET,POST | `/purchase/requests/new` | `pr.edit` | inv_pr | Edit |
| GET | `/purchase/returns/` | `preturn.index` | inv_returns | Index |
| GET | `/purchase/returns/<int:rid>` | `preturn.view` | inv_returns | View |
| POST | `/purchase/returns/<int:rid>/approve` | `preturn.approve` | inv_returns | Approve |
| POST | `/purchase/returns/<int:rid>/cancel` | `preturn.cancel` | inv_returns | Cancel |
| GET,POST | `/purchase/returns/new` | `preturn.new` | inv_returns | New |
| GET | `/purchase/rfq/` | `rfq.index` | inv_rfq | Index |
| GET | `/purchase/rfq/<int:rid>` | `rfq.view` | inv_rfq | View |
| POST | `/purchase/rfq/<int:rid>/cancel` | `rfq.cancel_rfq` | inv_rfq | Cancel rfq |
| POST | `/purchase/rfq/<int:rid>/quote` | `rfq.quote` | inv_rfq | Enter (or correct) one vendor's quotation: rate, discount and tax per item. |
| POST | `/purchase/rfq/<int:rid>/select` | `rfq.select` | inv_rfq | Vendor selection: the chosen quote per item; 'order' also makes one draft PO per chosen vendor. |
| POST | `/purchase/rfq/<int:rid>/vendor` | `rfq.add_vendor` | inv_rfq | Add vendor |
| GET,POST | `/purchase/rfq/new` | `rfq.new` | inv_rfq | New |
| GET | `/stock/` | `stock.index` | inv_stock | Index |
| GET | `/stock/adjustments/` | `adjust.index` | inv_adjust | Index |
| GET | `/stock/adjustments/<int:aid>` | `adjust.view` | inv_adjust | View |
| GET,POST | `/stock/adjustments/new` | `adjust.new` | inv_adjust | New |
| GET | `/stock/entries/` | `stockentry.index` | inv_entry | Index |
| GET | `/stock/entries/<int:xid>` | `stockentry.view` | inv_entry | View |
| GET,POST | `/stock/entries/new` | `stockentry.new` | inv_entry | New |
| GET | `/stock/expiry` | `stock.expiry` | inv_stock | Expiry |
| GET | `/stock/item/<int:iid>` | `stock.item` | inv_stock | Item |
| GET | `/stock/moves` | `stock.moves` | inv_stock | Moves |
| GET | `/stock/requests/` | `storereq.index` | inv_requests | Index |
| GET | `/stock/requests/<int:rid>` | `storereq.view` | inv_requests | View |
| POST | `/stock/requests/<int:rid>/close` | `storereq.close` | inv_requests | Main store: reject a pending request, or close a partly issued one (the rest won't be issued). |
| POST | `/stock/requests/<int:rid>/issue` | `storereq.issue` | inv_requests | The main store issues (part of) the request: a stock transfer to the sub-store. |
| GET,POST | `/stock/requests/new` | `storereq.new` | inv_requests | New |
| GET | `/stock/transfers/` | `transfers.index` | inv_transfers | Index |
| GET | `/stock/transfers/<int:tid>` | `transfers.view` | inv_transfers | View |
| GET,POST | `/stock/transfers/new` | `transfers.new` | inv_transfers | New |
| GET | `/vendors/` | `vendors.index` | vendors | Index |
| GET | `/vendors/<int:vid>` | `vendors.view` | vendors | View |
| POST | `/vendors/<int:vid>/contract` | `vendors.contract` | vendors | Contract |
| POST | `/vendors/<int:vid>/contract/<int:cid>` | `vendors.contract` | vendors | Contract |
| GET,POST | `/vendors/<int:vid>/edit` | `vendors.edit` | vendors | Edit |
| GET,POST | `/vendors/<int:vid>/evaluate` | `vendors.evaluate` | vendor_eval | Evaluate |
| POST | `/vendors/<int:vid>/price` | `vendors.price` | vendors | Price |
| POST | `/vendors/<int:vid>/price/<int:pid>` | `vendors.price` | vendors | Price |
| GET | `/vendors/contract-file/<int:cid>` | `vendors.contract_file` | vendors | Contract file |
| GET | `/vendors/evaluation` | `vendors.evaluation` | vendor_eval | Evaluation |
| GET,POST | `/vendors/new` | `vendors.edit` | vendors | Edit |

#### IP Billing

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/ip-billing/` | `ipbilling.index` | ip_billing | Index |
| GET | `/ip-billing/<int:aid>` | `ipbilling.account` | ip_billing | Account |
| POST | `/ip-billing/<int:aid>/clear` | `ipbilling.clear` | ip_billing | Clear |
| POST | `/ip-billing/<int:aid>/discount` | `ipbilling.discount` | ip_billing | Discount |
| POST | `/ip-billing/<int:aid>/finalise` | `ipbilling.finalise` | ip_billing | Finalise |
| POST | `/ip-billing/<int:aid>/payment` | `ipbilling.payment` | ip_billing | Payment |
| GET | `/ip-billing/<int:aid>/print` | `ipbilling.print_bill` | ip_billing | Print bill |
| POST | `/ip-billing/<int:aid>/reopen` | `ipbilling.reopen` | ip_billing | Reopen |

#### Insurance & Claims

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/insurance/eligibility/` | `elig.index` | ins_eligibility | List NPHIES eligibility checks (`ELG…`) with status/search filters and quick-check form. |
| POST | `/insurance/eligibility/check` | `elig.check` | ins_eligibility | Run NPHIES `CoverageEligibilityRequest` for a patient policy (optional `encounter_id`, `purpose`) via active transport (create). |
| GET | `/insurance/preauth/` | `preauth.index` | ins_preauth | Pre-authorisation list with status tabs, insurer filter and search. |
| GET,POST | `/insurance/preauth/new` | `preauth.new` | ins_preauth | Create pre-authorisation from OT estimate, IVF package estimate, admission, visit or patient (create). |
| GET | `/insurance/preauth/<int:paid>` | `preauth.view` | ins_preauth | View pre-authorisation, breakdown and decision actions. |
| GET,POST | `/insurance/preauth/<int:paid>/edit` | `preauth.edit` | ins_preauth | Edit Draft / Info requested pre-authorisation (edit). |
| POST | `/insurance/preauth/<int:paid>/refresh` | `preauth.refresh_estimate` | ins_preauth | Refresh Draft / Info requested pre-authorisation from current OT or IVF estimate (edit). |
| POST | `/insurance/preauth/<int:paid>/submit` | `preauth.submit` | ins_preauth | Submit pre-authorisation to insurer (edit). |
| POST | `/insurance/preauth/<int:paid>/decide` | `preauth.decide` | ins_preauth | Record insurer decision: Approved, Partly approved, Info requested or Rejected (approve). |
| POST | `/insurance/preauth/<int:paid>/cancel` | `preauth.cancel` | ins_preauth | Cancel pre-authorisation with reason (cancel). |
| GET | `/insurance/claims/` | `claims.index` | ins_claims | Claims list with status tabs, insurer filter, date range and totals. |
| GET,POST | `/insurance/claims/new` | `claims.new` | ins_claims | Create insurance claim grouping claimable Insurance bills of a patient (create). |
| GET | `/insurance/claims/<int:cid>` | `claims.view` | ins_claims | View claim, included bills, remittances and reconciliation form. |
| POST | `/insurance/claims/<int:cid>/submit` | `claims.submit` | ins_claims | Submit Draft claim to insurer (edit). |
| POST | `/insurance/claims/<int:cid>/reconcile` | `claims.reconcile` | ins_claims | Post insurer remittance (paid amounts into `payments` + disallowances) and update claim status (approve). |
| POST | `/insurance/claims/<int:cid>/writeoff/<int:cbid>` | `claims.writeoff` | ins_claims | Write off disallowed balance onto the bill's discount (approve). |
| POST | `/insurance/claims/<int:cid>/deny` | `claims.deny` | ins_claims | Mark Submitted claim Denied and release its bills (approve). |
| POST | `/insurance/claims/<int:cid>/cancel` | `claims.cancel` | ins_claims | Cancel claim when no payments have been posted (cancel). |
| GET | `/insurance/claims/<int:cid>/print` | `claims.print_claim` | ins_claims | Printable A4 insurance claim statement (print, audited). |
| GET | `/insurance/claims/reconciliation` | `claims.reconciliation` | ins_claims | Payer reconciliation summary and open-claim ageing (`0-30`, `31-60`, `61-90`, `90+` days). |
| GET | `/insurance/nphies/` | `nphies_msg.index` | nphies_messages | NPHIES messages log (filter by type, status and search). |
| GET | `/insurance/nphies/<int:mid>` | `nphies_msg.view` | nphies_messages | Inspect NPHIES message, live CHI profile validation issues, outbound FHIR Bundle and response JSON (view audited). |
| GET | `/insurance/nphies/<int:mid>/json` | `nphies_msg.download_json` | nphies_messages | Download outbound FHIR Bundle JSON (`application/fhir+json`). |
| POST | `/insurance/nphies/<int:mid>/send` | `nphies_msg.send` | nphies_messages | Dispatch validated FHIR Bundle via active transport (`MockTransport` or configured CHI HTTP endpoint) (edit). |
| POST | `/insurance/nphies/claim/<int:cid>/build` | `nphies_msg.claim_build` | nphies_messages | Build and CHI-validate FHIR `Claim` bundle for an insurance claim (create). |
| POST | `/insurance/nphies/claim/<int:cid>/send` | `nphies_msg.claim_send` | nphies_messages | Build, validate and dispatch FHIR `Claim` via active transport, updating claim status (create + `ins_claims:edit`). |
| POST | `/insurance/nphies/claim/<int:cid>/sync` | `nphies_msg.claim_sync` | nphies_messages | Poll NPHIES `PaymentReconciliation` / `ClaimResponse` and apply settlements, disallowances or denials onto claim & bills (edit + `ins_claims:approve`). |
| POST | `/insurance/nphies/preauth/<int:paid>/build` | `nphies_msg.preauth_build` | nphies_messages | Build and CHI-validate FHIR `Claim` (`preauthorization`) bundle for a pre-authorisation (create). |
| POST | `/insurance/nphies/preauth/<int:paid>/send` | `nphies_msg.preauth_send` | nphies_messages | Dispatch prior-authorisation FHIR `Claim` via active transport and apply `ClaimResponse` approval/query/rejection (create + `ins_preauth:edit`). |
| POST | `/insurance/nphies/preauth/<int:paid>/poll` | `nphies_msg.preauth_poll` | nphies_messages | Send NPHIES `Poll` bundle for deferred `ClaimResponse` and update pre-authorisation decision (edit + `ins_preauth:edit`). |
| POST | `/insurance/nphies/preauth/<int:paid>/communicate` | `nphies_msg.preauth_communicate` | nphies_messages | Send NPHIES `Communication` follow-up with optional clinical notes and authorised result attachments (create + `ins_preauth:edit`). |

#### Dialysis & Nephrology

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/dialysis/` | `dialysis.index` | dialysis | Daily haemodialysis chair board by date and shift, serology isolation zones, and RO water-quality QC alert. |
| GET,POST | `/dialysis/patients` | `dialysis.patients` | dialysis | Dialysis patient registry; POST (`create`) enrols a patient by MRN enforcing serology isolation for the default chair. |
| GET | `/dialysis/patient/<int:dp_id>` | `dialysis.patient` | dialysis | Patient dialysis profile: prescription, serology, vascular access history, Kt/V & session history. |
| POST | `/dialysis/patient/<int:dp_id>/update` | `dialysis.update_patient` | dialysis | Update prescription, dry weight, serology, default chair or status (`edit`). |
| POST | `/dialysis/patient/<int:dp_id>/access` | `dialysis.add_access` | dialysis | Record vascular access (`create`: AV fistula / graft / catheter). |
| POST | `/dialysis/access/<int:acc_id>/status` | `dialysis.access_status` | dialysis | Update vascular access status (`edit`). |
| POST | `/dialysis/schedule` | `dialysis.schedule` | dialysis | Schedule a haemodialysis session (`create`; hard-blocks serology zone mismatch and chair double-booking). |
| GET | `/dialysis/session/<int:sid>` | `dialysis.session` | dialysis | Session sheet: pre-dialysis, intra-dialysis flowsheet with alerts, post-dialysis & Kt/V. |
| POST | `/dialysis/session/<int:sid>/pre` | `dialysis.save_pre` | dialysis | Save pre-dialysis assessment (auto target UF from dry weight) and start session (`edit`). |
| POST | `/dialysis/session/<int:sid>/obs` | `dialysis.add_obs` | dialysis | Add intra-dialysis flowsheet observation with computed BP/HR/VP/TMP alerts (`create`). |
| POST | `/dialysis/session/<int:sid>/complete` | `dialysis.complete` | dialysis | Save post-dialysis values, actual UF, Kt/V (flags < 1.2), URR % and complete session (`edit`). |
| POST | `/dialysis/session/<int:sid>/status` | `dialysis.session_status` | dialysis | Mark a scheduled session `Missed` or `Cancelled` (`edit`). |
| GET | `/dialysis/session/<int:sid>/print` | `dialysis.session_print` | dialysis | Printable haemodialysis run sheet (print, audited). |
| GET,POST | `/dialysis/water-qc` | `dialysis.water_qc` | dialysis | RO water-quality QC log (`create` on POST; auto Pass/Fail vs AAMI/CBAHI limits; Fail requires corrective action). |
| GET,POST | `/dialysis/chairs` | `dialysis.chairs` | dialysis | Manage haemodialysis chairs and isolation zones (`edit` on POST). |
| POST | `/dialysis/patient/<int:dp_id>/prescription` | `dialysis.prescribe` | dialysis (view) + emr_patients (consult) | The nephrologist writes and signs the dialysis prescription (needed before the first session). |
| POST | `/dialysis/patient/<int:dp_id>/serology` | `dialysis.serology` | dialysis (edit) | Serology status, hepatitis B immunity and test dates (guideline schedule of tests due). |
| POST | `/dialysis/session/<int:sid>/charge` | `dialysis.charge` | dialysis (edit) | Post the session charge (HD01–HD04 by modality) of a completed session on its Dialysis bill (DLB; inpatients the IP account). |
| POST | `/dialysis/session/<int:sid>/med` | `dialysis.give_med` | dialysis (edit) | Record a medicine (EPO, iron …) prescribed on the visit as given in the session; optionally issued from the dialysis sub-store onto the session bill (medicines section). |
| GET,POST | `/emr/dialysis/encounter/<int:eid>` | `dialysisdoc.order` | emr_patients (POST consult) | D1: the nephrologist's dialysis order (modality, sessions / weekdays, shift, flows, dialyser, dialysate, anticoagulation, dry weight); a new order supersedes the active one. |
| POST | `/emr/dialysis/order/<int:oid>/stop` | `dialysisdoc.stop` | emr_patients (consult) | Stop the active order with a reason (cancels the booked sessions). |
| POST | `/emr/dialysis/order/<int:oid>/med` | `dialysisdoc.add_med` | emr_patients (consult) | Standing session medicine (EPO, iron …; allergy / interaction checked) with how often it is given. |
| POST | `/emr/dialysis/order-med/<int:mid>/stop` | `dialysisdoc.stop_med` | emr_patients (consult) | Stop a standing session medicine. |
| GET | `/dialysis/orders` | `dialysis.orders` | dialysis | New orders waiting for enrolment and active orders with no sessions booked ahead. |
| POST | `/dialysis/order/<int:oid>/accept` | `dialysis.accept` | dialysis (create) | Enrol the patient of a new order (serology, usual chair; isolation rules). |
| POST | `/dialysis/patient/<int:dp_id>/series` | `dialysis.book_series` | dialysis (create) | D3: book the order's weekdays for 1–12 weeks; clashing slots are skipped and listed. |
| POST | `/dialysis/patient/<int:dp_id>/cancel-future` | `dialysis.cancel_series` | dialysis (edit) | Cancel booked sessions from a date (reason). |
| POST | `/dialysis/session/<int:sid>/reschedule` | `dialysis.reschedule` | dialysis (edit) | Move a booked session (date, shift, chair; reason; same checks). |
| GET | `/dialysis/missed` | `dialysis.missed` | dialysis | Missed sessions per patient in the last 7 / 30 / 90 days. |
| GET | `/dialysis/today` | `dialysis.today` | dialysis or encounters (view) | Today's dialysis patients by shift with visit, payer and bill. |
| POST | `/dialysis/session/<int:sid>/arrive` | `dialysis.arrive` | dialysis or encounters (create) | D2: check-in – opens / links the session's visit; insured patients need the insurer's block approval (or self pay). |
| GET,POST | `/dialysis/approvals` | `dialysis.approvals` | dialysis, billing or ins_preauth (create) | Insurer block approvals of sessions (number, validity, amount per session); cancel while unused. |
| GET,POST | `/dialysis/kits` | `dialysis.kits` | dialysis (POST edit) | Consumables kit per modality. |
| POST | `/dialysis/session/<int:sid>/items` | `dialysis.issue` | dialysis (edit) | Issue the kit or one item from the dialysis sub-store onto the session bill (consumables section). |
| GET | `/dialysis/session/<int:sid>/bill-print` | `dialysis.bill_print` | dialysis (print) | Bilingual session bill by section (session, consumables, medicines, laboratory; audited). |

#### Biomedical, IT & Assets (BIT-1 … BIT-7)

| Method | Path | Endpoint | Auth | Notes |
|---|---|---|---|---|
| GET | `/assets/` | `assets.index` | assets (view) | Asset register: search/filter by class, status, department, warranty-expiring (60 days), life-support-without-backup. |
| GET | `/assets/export.csv` | `assets.export_csv` | assets (view) | Formula-safe CSV export of the asset register (audited). |
| GET, POST | `/assets/new` | `assets.new` | assets (create) | Register an asset (medical equipment / IT hardware / facility / furniture). New asset starts Awaiting acceptance; validates tag/serial/hostname uniqueness, ownership/return-date, risk inputs and sensitive-IT custodian. |
| GET | `/assets/<int:aid>` | `assets.view` | assets (view) | Asset detail: register, risk/IT classification, acceptance history, move history; flags life-support without backup. |
| GET, POST | `/assets/<int:aid>/edit` | `assets.edit` | assets (edit) | Edit asset master data (same validation as registration). |
| POST | `/assets/<int:aid>/accept` | `assets.accept` | assets (approve) | Record acceptance/commissioning: only for an asset Awaiting acceptance or after a failed acceptance; Pass needs every checklist line, and for medical equipment electrical-safety Pass and user training; a failure needs a note; no future time; Fail sets Out of service. Audited. |
| POST | `/assets/<int:aid>/move` | `assets.move` | assets (edit) | Move/transfer asset to a department/location; records move history and updates current location. |
| GET | `/assets/<int:aid>/tag` | `assets.tag` | assets (print) | Printable asset tag (Code 128) showing inventory no., department/location, serial, PM due, last electrical safety; marks OUT OF SERVICE when not in service. Audited. |
| GET | `/assets/contracts` | `assets.contracts` | asset_contracts (view) | BIT-2 contracts list: kind, status (Expired computed), ending in 30 / 60 / 90 days. |
| GET,POST | `/assets/contracts/new` | `assets.contract_new` | asset_contracts (create) | New warranty / AMC / CMC / lease / software-support contract (Draft); end after start. |
| GET | `/assets/contracts/<int:cid>` | `assets.contract_view` | asset_contracts (view) | Contract, covered assets, vendor visits done / PM visits committed; expired life-support cover flagged. |
| GET,POST | `/assets/contracts/<int:cid>/edit` | `assets.contract_edit` | asset_contracts (edit) | Edit a Draft contract. |
| POST | `/assets/contracts/<int:cid>/approve` | `assets.contract_approve` | asset_contracts (approve) | Draft → Active by a user other than the creator. |
| POST | `/assets/contracts/<int:cid>/terminate` | `assets.contract_terminate` | asset_contracts (approve) | Terminate with a reason. |
| POST | `/assets/contracts/<int:cid>/add-asset` | `assets.contract_add_asset` | asset_contracts (edit) | Cover an asset; an overlapping contract of the same kind is refused. |
| POST | `/assets/contracts/<int:cid>/remove-asset/<int:item_id>` | `assets.contract_remove_asset` | asset_contracts (edit) | Remove an asset from the contract. |
| POST | `/assets/contracts/<int:cid>/visit` | `assets.contract_visit` | asset_contracts (edit) | Vendor service visit on an Active contract; report upload checked by content (uploads.check). |
| GET | `/assets/contracts/visit/<int:vid>/file` | `assets.visit_file` | asset_contracts (view) | Vendor visit report file (uploads.send). |
| GET | `/assets/pm-plans` | `assets.pm_plans` | asset_pm (view) | BIT-3 PM / calibration / electrical-safety plans with computed due state (Overdue / Due ≤ 14 days / OK). |
| GET,POST | `/assets/pm-plans/new` | `assets.pm_plan_new` | asset_pm (create) | New plan: interval, checks each with acceptance criteria, optional copy to the same model. |
| POST | `/assets/pm-plans/<int:pid>/toggle` | `assets.pm_plan_toggle` | asset_pm (edit) | Stop / restart a plan (tag PM due date refreshed). |
| GET | `/assets/work-orders` | `assets.work_orders` | asset_pm (view) | Work orders (open by default), overdue highlighted. |
| POST | `/assets/work-orders/generate-due` | `assets.generate_due_wos` | asset_pm (create) | Open a work order (with the plan's checks) for every due plan without an open one. |
| GET,POST | `/assets/work-orders/new` | `assets.work_order_new` | asset_pm (create) | Corrective or recall work order for an asset. |
| GET | `/assets/work-orders/<int:wid>` | `assets.work_order_view` | asset_pm (view) | Work order: checks, parts, cost, contract cover; patient-safety quarantine shown. |
| GET | `/assets/work-orders/<int:wid>/certificate` | `assets.wo_certificate` | asset_pm (view) | Calibration certificate file. |
| POST | `/assets/work-orders/<int:wid>/start` | `assets.work_order_start` | asset_pm (edit) | Open → In progress with the engineer (asset_pm edit holder); corrective → asset Under repair. |
| POST | `/assets/work-orders/<int:wid>/issue-part` | `assets.work_order_issue_part` | asset_pm (edit) | Spare part from a Biomedical / IT sub-store, first expiry first (inventory.issue_fefo, kind Asset repair) at batch cost. |
| POST | `/assets/work-orders/<int:wid>/complete` | `assets.work_order_complete` | asset_pm (edit) | Every check Pass / Fail / N/A; any Fail → asset Out of service + corrective work order; calibration needs calibrated test equipment and a certificate; a quarantined device can't pass before its incident closes. |
| POST | `/assets/work-orders/<int:wid>/close` | `assets.work_order_close` | asset_pm (edit) | Close a completed work order, or cancel an open one with a reason. |
| GET | `/assets/recalls` | `assets.recalls` | asset_recalls (view) | BIT-6 recalls and condemnation / disposal requests. |
| GET,POST | `/assets/recalls/new` | `assets.recall_new` | asset_recalls (create) | SFDA safety alert / FSCA: matching assets found by manufacturer, model and serial list / range. |
| GET | `/assets/recalls/<int:rid>` | `assets.recall_view` | asset_recalls (view) | Recall with an action per matching asset. |
| POST | `/assets/recalls/<int:rid>/action/<int:aid>` | `assets.recall_action` | asset_recalls (edit) | Inspected / Updated / Removed (asset out of service) / Not affected, with a note. |
| POST | `/assets/recalls/<int:rid>/review` | `assets.recall_review` | asset_recalls (edit) | Close only when every matching asset has an action; records the SFDA reply Affected / Not affected. |
| POST | `/assets/<int:aid>/disposal` | `assets.disposal_request` | asset_recalls (create) | Condemnation request with repair history; beyond economic repair needs repairs > half the replacement cost. |
| POST | `/assets/disposals/<int:did>/decide` | `assets.disposal_decide` | asset_recalls (approve) | Committee (not the requester) condemns (asset Condemned, plans stopped) or rejects with a reason. |
| POST | `/assets/disposals/<int:did>/complete` | `assets.disposal_complete` | asset_recalls (edit) | Dispose of a condemned asset; data-holding / IT assets need the wipe method and certificate upload. |
| GET | `/assets/disposals/<int:did>/certificate` | `assets.disposal_file` | asset_recalls (view) | Data-wipe certificate file. |
| GET,POST | `/assets/depreciation` | `assets.depreciation` | asset_recalls (view; POST approve) | Straight-line monthly depreciation preview; run once per ended month (posted by gl_post source asset_depreciation). |
| GET | `/assets/dashboard` | `assets.dashboard` | asset_reports (view) | BIT-7 dashboard: status / class, PM due / overdue (high risk), tickets and SLA breaches, expiring contracts / licences, recalls, life-support without back-up. |
| GET | `/assets/reports` | `assets.reports` | asset_reports (view; print for format=print) | Date range: PM compliance, MTTR, MTBF, uptime, ticket SLA %, cost of ownership, replacement candidates; format=csv (formula-safe, audited) / print (audited). |
| GET,POST | `/helpdesk/new` | `helpdesk.new` | signed in | BIT-4 raise a ticket to Biomedical or IT (asset optional; life-support not working → Critical; patient-safety flag → incident + quarantine; Biomedical asset ticket → corrective work order). |
| GET | `/helpdesk/mine` | `helpdesk.mine` | signed in | The user's own tickets (resolved tickets auto-close after 3 days). |
| GET | `/helpdesk/biomedical` | `helpdesk.biomed` | helpdesk_biomed (view) | Biomedical queue with SLA due / breached. |
| GET | `/helpdesk/it` | `helpdesk.it` | helpdesk_it (view) | IT queue with SLA due / breached. |
| GET | `/helpdesk/facilities` | `helpdesk.facilities` | helpdesk_facilities (view) | Facilities queue (HK-4) with SLA due / breached; a facility ticket on an asset opens a corrective work order. |
| GET | `/helpdesk/<int:tid>` | `helpdesk.view` | self-checked: requester or the team's view | Ticket, SLA, comments (internal notes only for the team). |
| GET | `/helpdesk/<int:tid>/attachment` | `helpdesk.attachment` | self-checked: requester or the team's view | Ticket attachment (uploads.send). |
| POST | `/helpdesk/<int:tid>/comment` | `helpdesk.comment` | self-checked | Add a comment; internal only with the team's edit. |
| POST | `/helpdesk/<int:tid>/assign` | `helpdesk.assign` | self-checked: the team's edit | Assign to an engineer of the team (first response). |
| POST | `/helpdesk/<int:tid>/status` | `helpdesk.status_change` | self-checked: the team's edit | Start / hold (Vendor / Parts pause the SLA) / resolve (root cause; linked work order completed first) / NCMDR reference. |
| POST | `/helpdesk/<int:tid>/confirm` | `helpdesk.confirm` | self-checked: requester or the team's edit | Close (patient-safety needs the NCMDR reference) or reopen within 7 days of the resolution. |
| POST | `/helpdesk/<int:tid>/cancel` | `helpdesk.cancel` | self-checked: requester or the team's edit | Cancel before work starts (open corrective work order cancelled). |
| GET | `/sw-licences/` | `sw_licences.index` | sw_licences (view) | BIT-5 licence register: used seats, seats to release, expiring in 30 / 60 / 90 days. |
| GET,POST | `/sw-licences/new` | `sw_licences.new` | sw_licences (create) | New licence; a full licence key is refused (reference + last 4 only). |
| GET | `/sw-licences/<int:lid>` | `sw_licences.view` | sw_licences (view) | Licence, assignments, usage %, seats to release. |
| GET,POST | `/sw-licences/<int:lid>/edit` | `sw_licences.edit` | sw_licences (edit) | Edit the licence (same checks). |
| POST | `/sw-licences/<int:lid>/assign` | `sw_licences.assign` | sw_licences (edit) | Assign to a user (per user) or an IT asset (per device); above the seats only with sw_licences approve + true-up reason. |
| POST | `/sw-licences/<int:lid>/unassign/<int:aid>` | `sw_licences.unassign` | sw_licences (edit) | End an assignment (frees the seat). |

#### Ambulance & Fleet (AMB-1)

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/ambulance/` | `ambulance.index` | ambulance | Fleet dashboard: vehicle totals, availability, out-of-service and daily checks due; filter by status and search. |
| GET,POST | `/ambulance/vehicles` | `ambulance.vehicles` | ambulance (POST `create` or `edit`) | Vehicle register: code, plate, type, make / model / year, base, capacity, status, registration / insurance expiry, notes and active flag. |
| GET | `/ambulance/vehicle/<int:vid>` | `ambulance.vehicle` | ambulance | Vehicle card: details, document-expiry warning, latest readiness result and recent checks. |
| GET | `/ambulance/vehicle/<int:vid>/checks` | `ambulance.checks` | ambulance | Full readiness-check history for one vehicle. |
| GET,POST | `/ambulance/vehicle/<int:vid>/check/new` | `ambulance.check_new` | ambulance (POST `create`) | Shift readiness check: every active equipment / medication / safety / documentation line records found quantity, result, seal / lot / expiry and note; result is derived (Pass only when no line is Missing / Damaged / Expired, with a required action note on Fail). |
| GET | `/ambulance/check/<int:cid>` | `ambulance.check_view` | ambulance | Saved check with snapshot lines; old checks stay truthful after master items are edited or deactivated. |
| GET | `/ambulance/check/<int:cid>/print` | `ambulance.check_print` | ambulance (print) | Printable readiness-check sheet with signature lines (audited). |
| GET,POST | `/ambulance/checklist` | `ambulance.checklist` | ambulance (POST `create` or `edit`) | Maintain the shared shift-check lines (section, text, expected quantity, sort, active). |
| GET | `/ambulance/requests` | `ambulance.requests_list` | ambulance | Transport requests (AMB-2): filter by status/search; shows linked trip/vehicle. |
| GET,POST | `/ambulance/requests/new` | `ambulance.request_new` | ambulance (POST `create`) | Create a transport request (source, urgency, BLS/ALS/critical-care level, from/to, EHALA/1937, receiving/consent, needs). Patient/encounter/admission links may be prefilled. |
| GET | `/ambulance/request/<int:rid>` | `ambulance.request_view` | ambulance | Request detail with dispatch controls and trip timeline. |
| POST | `/ambulance/request/<int:rid>/update` | `ambulance.request_update` | ambulance (edit) | Complete a waiting request: receiving acceptance, consent, EHALA / 1937 references, level and the reason for a level below the risk score. |
| POST | `/ambulance/request/<int:rid>/dispatch` | `ambulance.request_dispatch` | ambulance (edit) | Dispatch a waiting request to a vehicle. Refused unless vehicle is active, Available, not on another trip, latest readiness check is Pass, and service level covers the request. Sets trip (AMT) Dispatched and vehicle On trip. |
| POST | `/ambulance/trip/<int:tid>/status` | `ambulance.trip_status` | ambulance (edit) | Advance a trip (Dispatched ? At pick-up ? Patient loaded ? Arrived ? Handover done ? Back in service) or Cancel/Divert (reason required; diversion records 1937 ref). Critical care can't reach Patient loaded on an incomplete checklist; Handover done needs the signed ePCR handover. Back in service posts the transport charge and frees the vehicle when no other active trip remains. |
| GET | `/ambulance/board` | `ambulance.board` | ambulance | Dispatch board: waiting requests by urgency/waiting time and vehicles with latest readiness result/current trip. |
| GET,POST | `/ambulance/crew` | `ambulance.crew` | ambulance (POST `create` or `edit`) | EMS staff profiles: employee, role (Driver/EMT/Paramedic/Nurse/Physician), ICU/NICU flags, driver licence, SCFHS licence and HR certificate (BLS/ACLS/PALS/NRP) status; competence summary per employee. |
| GET | `/ambulance/rosters` | `ambulance.rosters` | ambulance | Crew rosters for a date: each vehicle/shift shows the crew and whether it covers the vehicle's level. |
| GET,POST | `/ambulance/rosters/new` | `ambulance.roster_new` | ambulance (POST `create`) | Create a shift roster: pick vehicle/date/shift and crew members; expired licences/certificates block unless an EMS supervisor overrides with a reason (audited). |
| GET,POST | `/ambulance/rosters/<int:sid>/edit` | `ambulance.roster_edit` | ambulance (POST `edit`) | Edit a shift roster. |
| POST | `/ambulance/rosters/<int:sid>/cancel` | `ambulance.roster_cancel` | ambulance (edit) | Cancel a roster. |
| GET,POST | `/ambulance/trip/<int:tid>/record` | `ambulance.transfer_record` | ambulance (POST `create`/`edit`) | Patient care record (ePCR) for a trip: IFCT pre-transfer checklist with oxygen sufficiency, RSTP score / suggested level, en-route NEWS2 observations (incubator temperature for neonatal), medicines with witness, events and the ISBAR / ATMIST handover signature. Critical care can't depart on an incomplete checklist; Handover done needs the signed handover. |
| GET | `/ambulance/trip/<int:tid>/record/print` | `ambulance.transfer_record_print` | ambulance (print) | Printable ePCR (checklist, observations, medicines, events, handover); audited. |
| GET,POST | `/ambulance/vehicle/<int:vid>/stock` | `ambulance.vehicle_stock` | ambulance (POST `edit`) | Vehicle stock sub-store: create / link it, stock levels with expiry flags, restock transfers from the main store, and a restock request for short linked checklist items. |
| POST | `/ambulance/trip/<int:tid>/charge` | `ambulance.trip_charge` | ambulance (edit) | Retry posting the transport service of a completed trip when it could not be charged automatically. |
| GET,POST | `/ambulance/maintenance` | `ambulance.maintenance` | ambulance (POST `create` / `edit`) | Preventive plans by km / days and work orders; an open work order takes the vehicle out of service, completing or cancelling it updates the plan and frees the vehicle. |
| GET,POST | `/ambulance/fuel` | `ambulance.fuel` | ambulance (POST `create`) | Fuel log (litres, cost, odometer, station, card / receipt) with the cost per km per vehicle; the odometer can only increase. |
| GET,POST | `/ambulance/accidents` | `ambulance.accidents` | ambulance (POST `create`) | Ambulance accidents (Najm reference, location, damage, injuries, driver, harm); each also opens a Quality incident. |
| POST | `/ambulance/vehicle/<int:vid>/disinfect` | `ambulance.vehicle_disinfect` | ambulance (edit) | Record the terminal disinfection after a trip with an isolation patient and clear the dispatch block. |
| GET | `/ambulance/reports` | `ambulance.reports` | ambulance | KPIs for a date range: response / trip times, life-saving within 24 h, volumes by level / source / destination, cancellations and diversions, fleet utilisation / readiness / downtime / cost per km, crew hours and deterioration during transfer. |
| GET | `/ambulance/reports/print` | `ambulance.reports_print` | ambulance (print) | Printable ambulance KPI report (audited). |
| GET | `/ambulance/reports/export.csv` | `ambulance.reports_csv` | ambulance (print) | CSV export of the same KPIs (formula-safe, audited). |

#### Home Healthcare (HHC-1)

| Method | Path | Endpoint | Privilege | Purpose |
|---|---|---|---|---|
| GET | `/homecare/` | `homecare.index` | homecare | Home care enrolments by status / search, with open visit counts. |
| GET,POST | `/homecare/new` | `homecare.enrol` | homecare (POST `create`) | Enrol a patient (search by MRN): care level, referral, diagnosis, address / phone, consent, doctor and coordinator, `zone` (list `hc_zone`), `distance_km` (> 50 km needs `distance_reason`, MOH coverage radius). |
| GET | `/homecare/<int:eid>` | `homecare.enrolment` | homecare | Enrolment card: patient details, state change, care plan and visits. |
| POST | `/homecare/<int:eid>/plan` | `homecare.save_plan` | homecare (edit) | Save a care plan (goal, visits per week, optional Service Master service, dates, instructions); replaces the active one. |
| POST | `/homecare/<int:eid>/visit` | `homecare.schedule_visit` | homecare (edit) | Schedule a visit (kind, date / time, assigned clinician); refused when the enrolment is not Active or the clinician already has an open visit at that time; takes the next place on the clinician's route. |
| POST | `/homecare/<int:eid>/status` | `homecare.change_status` | homecare (edit) | Active / On hold / Discharged (reason required); discharge closes the plan and cancels open visits. |
| GET | `/homecare/visits` | `homecare.visits` | homecare | The day's visit worklist (date and kind filters). |
| GET | `/homecare/route` | `homecare.route` | homecare | Route planner (HHC-4a): the day's open visits per clinician in route order, with address, zone, phone and check-in pin; missed / cancelled listed under it. |
| POST | `/homecare/route/move` | `homecare.route_move` | homecare (edit) | Move a visit `up` / `down` its clinician's route for the day (`vid`, `direction`). |
| GET | `/homecare/route/print` | `homecare.route_print` | homecare (print) | Printable route sheet for a day (`date`, optional `user_id`), audited. |
| GET,POST | `/homecare/visit/<int:vid>` | `homecare.visit` | homecare (POST `edit`) | Visit page: `action` = `checkin` (visit-bag ticks `bag_<id>` OK / Missing + `bag_note_<id>`), `checkout` (GPS), `complete` (needs the check-in; the first visit needs the home medicine list or `no_meds`), `miss` (`missed_reason`, `missed_note`), `cancel`; home medicines `med_add` (nurse), `med_decide` / `med_review` (doctor, emr_patients consult; New / Change need the prescription first). |
| POST | `/homecare/visit/<int:vid>/sample` | `homecare.visit_sample` | homecare (edit) | Home sample collection (creates the lab sample from the pending orders, reusing the laboratory engine) and dispatch of the sample to the laboratory, with cold-box temperatures. |
| POST | `/homecare/visit/<int:vid>/prescribe` | `homecare.visit_prescribe` | homecare (edit) | Prescribe from the visit with the EMR engine (allergy / interaction checks); the medicine goes to the pharmacy of the patient's open visit; `rec_line_id` links it to a New / Change home-medicine line. |
| POST | `/homecare/<int:eid>/delivery` | `homecare.create_delivery` | homecare (edit) | Prepare a pharmacy delivery from an open pharmacy invoice of the patient. |
| GET,POST | `/homecare/delivery/<int:did>` | `homecare.delivery` | homecare (POST `edit`) | Delivery page: options (cold chain, ID verified, collect on delivery), dispatch, mark delivered (collecting the balance), or fail (cancels the invoice with a credit note and returns the stock). |
| GET | `/homecare/<int:eid>/print` | `homecare.print_plan` | homecare (print) | Printable care plan with recent visits (audited). |

#### Telemedicine (TM-1)

| Method | Path | Endpoint | Privilege | Purpose |
|---|---|---|---|---|
| GET | `/telemedicine/` | `telemedicine.index` | telemedicine | The day's sessions (status filter) with consent and status, and the telemedicine appointments. |
| POST | `/telemedicine/from-appointment/<int:aid>` | `telemedicine.from_appointment` | telemedicine (create) | Open (or create) the session of a telemedicine appointment. |
| GET,POST | `/telemedicine/new` | `telemedicine.new` | telemedicine (POST `create`) | Book a session (patient by MRN, Video / Phone, time, doctor, reason, meeting link, consent). |
| GET,POST | `/telemedicine/<int:sid>` | `telemedicine.session` | telemedicine (POST `edit`) | Session page: record consent, start, end with a note / recommendation / follow-up, cancel or no show. |
| POST | `/telemedicine/<int:sid>/reading` | `telemedicine.add_reading` | telemedicine (edit) | Record a home-device reading (`parameter`, `value`, `source`), judged against the patient's limits when an Active monitoring enrolment exists (feeds the alert queue), else the fixed thresholds (TM-3). |
| GET | `/telemedicine/<int:sid>/print` | `telemedicine.print_session` | telemedicine (print) | Printable consultation summary (audited). |
| GET | `/telemedicine/monitoring/` | `rpm.index` | telemedicine (view) | Remote monitoring enrolments (`status`: Active / Paused / Ended / all) with the last reading and open alerts (TM-3a). |
| GET, POST | `/telemedicine/monitoring/new` | `rpm.new` | telemedicine (view) + emr_patients (consult) | Enrol a patient (`pid` / `mrn`, `condition`, `doctor_id`, `expected_every_hours`, `consent_by`, `consent_method`, `device_note`, `session_id`); consent required, one Active / Paused per condition; starting limits copied. |
| GET | `/telemedicine/monitoring/<int:eid>` | `rpm.enrolment` | telemedicine (view) | Enrolment: consent, limits, alerts, readings. |
| POST | `/telemedicine/monitoring/<int:eid>/thresholds` | `rpm.thresholds` | telemedicine (view) + emr_patients (consult) | Save the patient's limits (`low_<parameter>`, `high_…`, `critical_low_…`, `critical_high_…`); low < high, critical outside them; audited old → new. |
| POST | `/telemedicine/monitoring/<int:eid>/status` | `rpm.change_status` | telemedicine (edit) | Pause / resume / end (`status`, `end_reason`, `note`); ending needs a reason, *Patient withdrew* allowed any time. |
| POST | `/telemedicine/monitoring/<int:eid>/reading` | `rpm.reading` | telemedicine (edit) | Record a reading against the patient's limits (Active only); raises or updates the alert (TM-3b). |
| GET | `/telemedicine/monitoring/alerts` | `rpm.alerts` | telemedicine (view) | Alert queue (`tab` Open / Acknowledged / Closed, `doctor_id`): Critical first, minutes waiting, overdue (Critical 60 min, Warning 24 h); *No readings* list. |
| GET, POST | `/telemedicine/monitoring/alert/<int:aid>` | `rpm.alert` | telemedicine (view; edit to act) | Alert: `step=acknowledge` (`action`, `action_note`; *Booked visit* books a telemedicine appointment from `follow_doctor_id`, `follow_date`, `follow_time`) or `step=close` (`outcome`) (TM-3c). |
| GET | `/telemedicine/monitoring/<int:eid>/print` | `rpm.print_trend` | telemedicine (print) | Printable monitoring record: limits, readings, alerts (audited). |

#### Dietary & Nutrition

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/dietary/` | `dietary.index` | dietary | Inpatient dietary board: bed, active diet order, food allergies, 24-hour nutritional screening status, trays today; tabs `All`, `Screening due`, `No diet order`, `High risk`, `NPO`, `Food allergy`. |
| GET | `/dietary/admission/<int:aid>` | `dietary.patient` | dietary | Patient dietary chart: food-allergy banner, active & past diet orders, 24-hour nutritional screens & dietitian assessments, meal trays & intake. |
| POST | `/dietary/admission/<int:aid>/order` | `dietary.order_diet` | dietary | Place or change the active diet order (`create`; requires allergy confirmation note if active Food allergies exist; switching to NPO cancels today's Planned trays). |
| POST | `/dietary/order/<int:oid>/stop` | `dietary.stop_order` | dietary | Stop an active diet order with `stop_reason` (`edit`). |
| POST | `/dietary/admission/<int:aid>/screen` | `dietary.screen` | dietary | Record a nutritional risk screen (`create`; computes BMI, score, Low/Moderate/High risk, auto-flags dietitian review). |
| POST | `/dietary/screen/<int:sid>/assess` | `dietary.assess` | dietary | Record or update the dietitian assessment note, care plan and follow-up date (`edit`). |
| GET,POST | `/dietary/kitchen` | `dietary.kitchen` | dietary | Kitchen production sheet by `meal_date` and `meal_slot`; POST (`create`) generates trays idempotently for active non-NPO diet orders with food-allergy snapshots. |
| POST | `/dietary/tray/<int:tid>/status` | `dietary.tray_status` | dietary | Update tray status (`Planned` / `Prepared` / `Delivered` / `Held` / `Cancelled`) and bedside intake % (`edit`). |
| GET | `/dietary/kitchen/print` | `dietary.kitchen_print` | dietary | Printable kitchen production sheet (print, audited). |
| GET | `/dietary/tray/<int:tid>/card` | `dietary.tray_card` | dietary | Printable bilingual meal tray card with Code 128 barcode and food-allergy warning (print, audited). |
| GET,POST | `/dietary/setup` | `dietary.setup` | dietary | Diet types master: add, edit, activate / deactivate (`edit` on POST). |
| POST | `/dietary/request/<int:rid>/decide` | `dietary.decide_request` | dietary (edit) | The dietitian accepts (starts) or rejects (reason) a nurse's diet order. |
| GET | `/dietary/outpatients` | `dietary.outpatients` | dietary (view) | Outpatient nutrition counselling: referrals by status. |
| GET, POST | `/dietary/consult/<int:cid>` | `dietary.consult` | dietary (view; create to record / cancel) | Counselling: weight / height / BMI, assessment, diet advice, goals, follow-up. |
| GET | `/dietary/consult/<int:cid>/print` | `dietary.consult_print` | dietary (print) | Bilingual diet advice sheet (audited). |
| POST | `/dietary/meal-request/<int:rid>/status` | `dietary.meal_request_status` | dietary (edit) | The kitchen marks an extra / companion meal Prepared or Delivered. |
| GET, POST | `/emr/diet/admission/<int:aid>` | `dietdoc.order` | emr_patients (view; consult to order / stop / confirm) | The doctor's diet order (starts at once, allergen groups must be excluded); confirm / decline a dietitian's change. |
| POST | `/emr/diet/request/<int:rid>` | `dietdoc.request_diet` | emr_patients (consult) | Admission orders: the diet to start at admission (applied by ADT). |
| POST | `/emr/diet/encounter/<int:eid>/refer` | `dietdoc.refer` | emr_patients (consult) | Refer an outpatient / ER visit to the dietitian. |
| GET, POST | `/nursing/meals/admission/<int:aid>` | `dietmeal.meals` | doctor (emr_patients consult) or nurse (nursing_triage create) | Extra food for the patient (follows the diet, not while NPO) and companion meals; cancel before the kitchen prepares. |
| GET, POST | `/nursing/meals/admission/<int:aid>/diet` | `dietmeal.nurse_diet` | nursing_triage (create) | The nurse writes a named doctor's diet order; it waits for the dietitian. |

#### Housekeeping

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/housekeeping/` | `housekeeping.index` | housekeeping | Bed Cleaning: beds waiting by station (Pending / In progress, waiting time) and beds cleaned today. |
| GET | `/facilities/cleaning` | `fac.cleaning` | hk_cleaning (view) | HK-1 the day's cleaning rounds per area (made on load from cleans a day; past pending = Missed), areas list. |
| POST | `/facilities/cleaning/task/<int:tid>/done` | `fac.task_done` | hk_cleaning (create) | Record a round; a High-risk area needs every checklist item. |
| POST | `/facilities/cleaning/task/<int:tid>/missed` | `fac.task_missed` | hk_cleaning (edit) | Mark a round missed with the reason. |
| POST | `/facilities/cleaning/task/<int:tid>/inspect` | `fac.task_inspect` | hk_cleaning (approve) | Inspection by someone other than the cleaner: score % of items; below fac_settings.inspection_pass_pct → Fail + a re-clean round. |
| POST | `/facilities/areas` | `fac.area_save` | hk_cleaning (edit) | Add / edit a cleaning area (risk High / Moderate / Low, 1–12 cleans a day, active). |
| GET | `/facilities/linen` | `fac.linen` | hk_linen (view) | HK-2 laundry clean stock, areas below par, laundry batches. |
| POST | `/facilities/linen/items` | `fac.linen_item_save` | hk_linen (edit) | Add a linen item. |
| POST | `/facilities/linen/par` | `fac.linen_par_save` | hk_linen (edit) | Par level of an item in an area. |
| POST | `/facilities/linen/move` | `fac.linen_move` | hk_linen (create) | Purchase into the laundry, issue to an area or condemn (reason); issue / condemn limited to the clean stock. |
| POST | `/facilities/linen/batch` | `fac.linen_batch_new` | hk_linen (create) | Soiled linen received from an area (infectious flag); more than the area holds needs 'count checked'. |
| POST | `/facilities/linen/batch/<int:bid>/clean` | `fac.linen_batch_clean` | hk_linen (edit) | Process a batch: thermal disinfection 65 °C ≥ 10 min or 71 °C ≥ 3 min, clean + rejected = received, rejections explained. |
| GET | `/facilities/waste` | `fac.waste` | hk_waste (view) | HK-3 waste on site (hazardous past fac_settings.waste_storage_hours flagged), manifests, 30-day totals, licensed transporters. |
| POST | `/facilities/waste/bag` | `fac.waste_bag` | hk_waste (create) | Collection of a bag: area, category (colour), kg; hazardous must be sealed and labelled. |
| POST | `/facilities/waste/contractors` | `fac.waste_contractor_save` | hk_waste (edit) | Transporter with its MWAN licence number and validity. |
| POST | `/facilities/waste/manifest` | `fac.waste_manifest` | hk_waste (edit) | Hand ticked hazardous bags to a transporter with a valid licence (vehicle, driver, transporter signed); general waste refused. |
| GET | `/facilities/waste/manifest/<int:mid>` | `fac.manifest_view` | hk_waste (view) | Manifest with bags and kg by category; ?print=1 prints the transport document (audited). |
| POST | `/facilities/waste/manifest/<int:mid>/close` | `fac.manifest_close` | hk_waste (edit) | Close with the treatment certificate (number + upload checked by content) and treated kg; a gap above fac_settings.weight_tolerance_pct needs a note. |
| GET | `/facilities/waste/manifest/<int:mid>/certificate` | `fac.manifest_certificate` | hk_waste (view) | Treatment certificate file (uploads.send). |
| GET | `/facilities/rounds` | `fac.rounds` | fac_rounds (view) | HK-4 monitoring points on Facility assets (due by frequency, last reading, out of range), generators and load tests. |
| POST | `/facilities/rounds/point` | `fac.point_save` | fac_rounds (edit) | New monitoring point: Facility asset, system, parameter, unit, low / high, Daily / Weekly / Monthly. |
| POST | `/facilities/rounds/point/<int:pid>/reading` | `fac.reading` | fac_rounds (create) | Record a reading; out of range opens a corrective work order on the asset (assets_pm.create_wo) unless one is open. |
| POST | `/facilities/rounds/generator` | `fac.generator_test` | fac_rounds (create) | Generator load test: Pass only with ≥ 30 min, ≥ 30 % load, transfer ≤ 10 s; a failure opens a corrective work order. |
| GET | `/facilities/` | `fac.dashboard` | fac_dashboard (view) | HK dashboard: cleaning rounds done today, failed inspections, beds waiting, linen below par, hazardous waste stored too long, open manifests, facility readings due / out of range, generator tests due, open facility tickets. |
| POST | `/housekeeping/<int:jid>/done` | `housekeeping.done` | housekeeping | Mark the bed clean (optional note): the bed is available again unless blocked. |
| POST | `/housekeeping/<int:jid>/start` | `housekeeping.start` | housekeeping | Start cleaning a bed (Pending → In progress). |

#### Master

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET,POST | `/master/blood-bank/` | `bbmaster.products` | bb_master | Blood Bank ISBT Product Master landing view (`create` / `edit`). |
| GET,POST | `/master/blood-bank/products` | `bbmaster.products` | bb_master | List, add, or toggle ISBT 128 product definitions (code, shelf life, storage temp, screening flags). |
| GET,POST | `/master/blood-bank/products/<int:pid>` | `bbmaster.products` | bb_master | Edit an existing ISBT product definition. |
| GET,POST | `/master/blood-bank/questions` | `bbmaster.questions` | bb_master | Manage donor health questionnaire questions, conditional sub-questions, and auto-deferral rules per ISBT product. |
| GET,POST | `/master/blood-bank/questions/<int:qid>` | `bbmaster.questions` | bb_master | Edit an existing questionnaire question or sub-question. |
| GET,POST | `/master/blood-bank/bags` | `bbmaster.bags` | bb_master | Blood Bag Master linking bag types to ISBT products and empty blood bag store items (`Blood bag`). |
| GET,POST | `/master/blood-bank/bags/<int:bid>` | `bbmaster.bags` | bb_master | Edit a Blood Bag Master definition. |
| GET,POST | `/master/blood-bank/settings` | `bbmaster.settings` | bb_master | ISBT 128 facility identification number (FIN, one letter + four digits; placeholder `W0000` until ICCBBA assigns one) (`edit`). |
| GET,POST | `/master/blood-bank/tests` | `bbmaster.tests` | bb_master | Infection (TTI) screening tests that must be non-reactive before release (seeded HIV, HBsAg, anti-HBc, anti-HCV, syphilis, HTLV, NAT). |
| GET,POST | `/master/blood-bank/tests/<int:tid>` | `bbmaster.tests` | bb_master | Edit a test (code, name, Arabic name, method, order, active). |
| GET,POST | `/master/clinics` | `master.clinics` | clinics | Clinics |
| GET,POST | `/master/clinics/<int:cid>` | `master.clinics` | clinics | Clinics |
| GET,POST | `/master/complaints` | `clinicalmaster.complaints` | chief_complaints | Complaints |
| GET | `/master/order-sets/` | `ordersets.index` | order_sets | Order sets (`q`: name, diagnosis code, department) with service / medicine counts. |
| GET,POST | `/master/order-sets/new` | `ordersets.new` | order_sets | New order set (create): name, description, department_id, diagnosis_codes (ICD-10 prefixes), active. |
| GET | `/master/order-sets/<int:sid>` | `ordersets.view` | order_sets | A set's lines, with the service picker and the prescribing form to add lines (edit). |
| GET,POST | `/master/order-sets/<int:sid>/edit` | `ordersets.edit` | order_sets | Edit the set's details (edit); deactivate instead of deleting. |
| POST | `/master/order-sets/<int:sid>/services` | `ordersets.add_services` | order_sets | Add services (edit): svc_id / svc_qty / svc_priority / svc_note lists; surgery and duplicates refused. |
| POST | `/master/order-sets/<int:sid>/medicine` | `ordersets.add_medicine` | order_sets | Add a medicine (edit): generic_id / dose_id / item_id or drug, dose, route, frequency, duration, instructions. |
| POST | `/master/order-sets/line/<int:lid>/remove` | `ordersets.remove_line` | order_sets | Remove a line (edit). |
| GET | `/emr/order-sets/encounter/<int:eid>` | `ordersetuse.pick` | emr_patients | Use an order set on an editable visit (consult): active sets, matching diagnoses then department first; `set_id` shows its lines ticked. |
| POST | `/emr/order-sets/encounter/<int:eid>/apply` | `ordersetuse.apply` | emr_patients | Apply the ticked lines (consult): set_id, line_id list, priority_<line>; services as one requisition via `orders.place_services` (IP: posted to the IP account), medicines via `emr.check_prescription` (alerting ones left out and named). |
| GET,POST | `/master/complaints/<int:cid>` | `clinicalmaster.complaints` | chief_complaints | Complaints |
| GET | `/emr/other-facilities/<int:pid>` | `groupchart.page` | emr_patients | E2-3 one patient's records at the other facilities, read only; care team or a reason (8 hours). |
| GET | `/admin/facilities/` | `sites.index` | facilities | The group's facilities, and why a further one can't be made yet. |
| GET,POST | `/admin/facilities/new` | `sites.edit` | facilities | New facility (edit; PostgreSQL and `HMS_MULTI_FACILITY=yes`). |
| GET,POST | `/admin/facilities/<int:fid>` | `sites.edit` | facilities | Edit or close a facility (edit). |
| GET,POST | `/admin/facilities/entity/new` | `sites.entity` | facilities | New legal entity (edit). |
| GET,POST | `/admin/facilities/entity/<int:eid>` | `sites.entity` | facilities | Edit a legal entity: names, VAT and CR number (edit). |
| GET,POST | `/admin/facilities/groups` | `sites.groups` | facilities | Location groups that tick several facilities at once on the masters (edit). |
| POST | `/admin/facilities/work-at` | `sites.switch` | signed in | Work at another of the own facilities. |
| GET | `/master/number-series/` | `numbering.index` | number_series | Every number series with its next number and restart. |
| GET,POST | `/master/number-series/<key>` | `numbering.edit` | number_series | One series; POST previews or saves (edit) prefix, date, separator, digits, restart, next number. |
| GET,POST | `/master/encounter-types/` | `enctypes.index` | encounter_types | Encounter types list; POST adds one (create). Name, runs as OP / ER, follow-up flag, order, active. |
| GET,POST | `/master/encounter-types/<int:tid>` | `enctypes.index` | encounter_types | Edit an encounter type (edit); OP / ER can't change once it has visits. |
| GET | `/master/deleted/` | `recycle.index` | recycle_bin | Index |
| GET | `/master/deleted/photo/<int:row_id>` | `recycle.photo` | recycle_bin | Preview of a deleted patient photo. |
| POST | `/master/deleted/restore` | `recycle.restore_view` | recycle_bin | Restore view |
| GET,POST | `/master/departments` | `master.departments` | departments | Departments |
| GET,POST | `/master/departments/<int:did>` | `master.departments` | departments | Departments |
| GET | `/master/diagnostics/lab-tests` | `diagmaster.lab_tests` | diag_setup | Lab tests |
| GET,POST | `/master/diagnostics/lab-tests/<int:sid>` | `diagmaster.lab_test` | diag_setup | Lab test |
| GET,POST | `/master/diagnostics/lab-tests/<int:sid>/param/<int:pid>` | `diagmaster.lab_test` | diag_setup | Lab test |
| GET,POST | `/master/diagnostics/resources` | `diagmaster.resources` | diag_setup | Resources |
| GET,POST | `/master/diagnostics/resources/<int:rid>` | `diagmaster.resources` | diag_setup | Resources |
| GET,POST | `/master/diagnostics/settings` | `diagmaster.settings` | diag_setup | Settings |
| GET,POST | `/master/drugs/doses` | `drugs.doses` | drug_doses | Doses |
| GET,POST | `/master/drugs/doses/<int:did>` | `drugs.doses` | drug_doses | Doses |
| GET,POST | `/master/drugs/doses/<int:did>/locations` | `drugs.dose_locations` | drug_doses | The usual route, dose, frequency and duration at chosen locations (edit there; several facilities only). |
| GET,POST | `/master/drugs/generics` | `drugs.generics` | drug_generics | Generics |
| GET,POST | `/master/drugs/generics/<int:gid>` | `drugs.generics` | drug_generics | Generics |
| GET,POST | `/master/drugs/interactions/` | `interactions.index` | drug_interactions | Index |
| GET,POST | `/master/drugs/interactions/<int:iid>` | `interactions.index` | drug_interactions | Index |
| GET,POST | `/master/drugs/items` | `drugs.items` | drug_items | Items |
| GET,POST | `/master/drugs/items/<int:iid>` | `drugs.items` | drug_items | Items |
| GET,POST | `/master/icd10` | `clinicalmaster.icd10` | icd10 | Icd10 |
| GET,POST | `/master/icd10/<int:iid>` | `clinicalmaster.icd10` | icd10 | Icd10 |
| POST | `/master/icd10/import` | `clinicalmaster.icd10_import` | icd10 | Add codes from an uploaded CSV / text file: code, description per line (a header line is skipped); `code_system` ICD-10 / ICD-10-AM. |
| GET | `/master/code-sets/` | `codesets.index` | code_sets | Code sets: diagnosis coding system, SBS / SFDA / LOINC list sizes, coverage of services / medicines / lab parameters, codes not in the list (`?show=SBS` opens the missing list) |
| POST | `/master/code-sets/<system>/import` | `codesets.import_catalogue` | code_sets | Import a code list (create): `system` SBS / SFDA / LOINC, `file` (CSV or tab: code, display; a header picks the columns), `update`, `replace` (retire codes missing from the file); up to 64 MB |
| POST | `/master/code-sets/settings` | `codesets.save_settings` | code_sets | `diagnosis_code_system` ICD-10 / ICD-10-AM (edit); refused while the system has no active codes |
| GET,POST | `/master/e-invoicing/` | `einvoice.index` | einvoicing | Seller details, VAT rate, on / off (POST edit; switching on needs every seller field; VAT number 15 digits starting and ending with 3; postal code 5 digits); issued documents; `?verify=1` checks the invoice chain |
| GET,POST | `/master/nphies/` | `nphies.settings_view` | nphies_setup | Facility NPHIES licence ID, mode (`Mock` / `Sandbox` / `Production`), endpoint URL and payer mapping table (`POST edit`) |
| POST | `/master/nphies/payers` | `nphies.payer_save` | nphies_setup | Add an insurance company to NPHIES payer ID / VAT number mapping (`edit`) |
| POST | `/master/nphies/payers/<int:pid>` | `nphies.payer_save` | nphies_setup | Update an insurance company's NPHIES payer ID / VAT number mapping (`edit`) |
| GET,POST | `/master/inventory/stores` | `invmaster.stores` | inv_setup | Stores |
| GET,POST | `/master/inventory/stores/<int:sid>` | `invmaster.stores` | inv_setup | Stores |
| GET,POST | `/master/inventory/taxes` | `invmaster.taxes` | inv_setup | Taxes |
| GET,POST | `/master/inventory/taxes/<int:tid>` | `invmaster.taxes` | inv_setup | Taxes |
| GET | `/master/ip/` | `ipsetup.hierarchy` | ip_setup | Bed Master: Building → Floor → Nursing Station → Unit / Ward or Room → Bed. |
| GET,POST | `/master/ip/beds` | `ipsetup.beds` | ip_setup | Beds |
| GET,POST | `/master/ip/beds/<int:bid>` | `ipsetup.beds` | ip_setup | Beds |
| GET,POST | `/master/ip/buildings` | `ipsetup.buildings` | ip_setup | Buildings and their floors (one page: a building form and a floor form). |
| GET,POST | `/master/ip/buildings/<int:bid>` | `ipsetup.buildings` | ip_setup | Buildings and their floors (one page: a building form and a floor form). |
| GET,POST | `/master/ip/categories` | `ipsetup.categories` | ip_setup | Categories |
| GET,POST | `/master/ip/categories/<int:cid>` | `ipsetup.categories` | ip_setup | Categories |
| GET | `/master/ip/hierarchy` | `ipsetup.hierarchy` | ip_setup | Bed Master: Building → Floor → Nursing Station → Unit / Ward or Room → Bed. |
| GET,POST | `/master/ip/rooms` | `ipsetup.rooms` | ip_setup | Rooms of a nursing station (no unit / ward): single, dual, triple or multi occupancy – the room's beds. |
| GET,POST | `/master/ip/rooms/<int:rid>` | `ipsetup.rooms` | ip_setup | Rooms of a nursing station (no unit / ward): single, dual, triple or multi occupancy – the room's beds. |
| GET,POST | `/master/ip/stations` | `ipsetup.stations` | ip_setup | Stations |
| GET,POST | `/master/ip/stations/<int:sid>` | `ipsetup.stations` | ip_setup | Stations |
| GET,POST | `/master/ip/wards` | `ipsetup.wards` | ip_setup | Units / wards (ICU, general wards): beds straight in the unit, no rooms; `gender` Any / Male / Female (refused while a patient of the other gender is admitted there). |
| GET,POST | `/master/ip/wards/<int:wid>` | `ipsetup.wards` | ip_setup | Units / wards (ICU, general wards): beds straight in the unit, no rooms. |
| GET | `/master/price-lists/` | `pricelists.index` | price_lists | Price lists |
| GET,POST | `/master/price-lists/new` | `pricelists.new` | price_lists | New list (copy from another, ± %) |
| GET | `/master/price-lists/<int:lid>` | `pricelists.view` | price_lists | Service / item prices of a list; `?tab=` services / items / packages (IVF) / surgery (flat operation packages) |
| GET,POST | `/master/price-lists/<int:lid>/edit` | `pricelists.edit` | price_lists | Edit list details |
| GET,POST | `/master/price-lists/<int:lid>/version` | `pricelists.version` | price_lists | The list copied with every price for chosen locations (create there; several facilities only). |
| GET,POST | `/master/templates/<int:tid>/version` | `formtemplates.version` | form_templates | The note template with its headings copied for chosen locations (create there; several facilities only). |
| GET,POST | `/master/vital-templates/<int:tid>/version` | `vitalmaster.template_version` | vital_templates | The scored template copied for chosen locations (create there; several facilities only). |
| GET,POST | `/master/order-sets/<int:sid>/version` | `ordersets.version` | order_sets | The order set with its lines copied for chosen locations (create there; several facilities only). |
| GET,POST | `/master/consent-texts/<area>` | `consentver.index` | self-checked | Consent texts per location (`ot` or `ivf`): list, new text (ot_tariff / ivf_consent_forms edit there; several facilities only). |
| GET,POST | `/master/consent-texts/<area>/<int:vid>` | `consentver.index` | self-checked | Change one location's consent text. |
| POST | `/master/price-lists/<int:lid>/prices` | `pricelists.save_prices` | price_lists | Save prices (empty = remove) `tab=packages`: IVF package stage prices (`price_list_packages`); `tab=surgery`: flat operation prices of Surgery services (`price_list_surgery_packages`, other services ignored). |
| GET, POST | `/master/payer-contracts/` | `contracts.index` | payer_contracts (view; POST create) | Payer contracts per insurer (and plan) and a new contract (PC). |
| GET, POST | `/master/payer-contracts/<int:cid>` | `contracts.view` | payer_contracts (view; POST edit) | Contract rules: service / sub-category / category / all medicines / inpatient admission, optional amount threshold, OP / IP / ER, *Approval required* or *Not covered*; activate / deactivate (PC). |
| GET,POST | `/master/payer-contracts/<int:cid>/version` | `contracts.version` | payer_contracts | The contract with its rules and patient shares copied for chosen locations (create there; several facilities only). |
| GET, POST | `/master/payer-contracts/desk` | `contracts.desk` | billing or ins_preauth (view; POST create; shared) | Insurance approvals desk: requests waiting with minutes (deemed approved after 60 minutes, CHI), IP services awaiting approval and ER services to notify (prepare the pre-authorisation), emergency admissions to notify within 24 hours, OP medicines needing approval (record the approval number) (PC). |
| GET,POST | `/master/services/` | `services.index` | services | Index |
| GET,POST | `/master/services/<int:sid>` | `services.index` | services | Index |
| GET,POST | `/master/services/<int:sid>/locations` | `services.locations` | services | The service's price at one, several or all locations (edit there; several facilities only). |
| GET,POST | `/master/services/categories` | `services.categories` | services | Categories |
| GET,POST | `/master/services/categories/<int:cid>` | `services.categories` | services | Categories |
| GET,POST | `/master/services/subcategories` | `services.subcategories` | services | Subcategories |
| GET,POST | `/master/services/subcategories/<int:sid>` | `services.subcategories` | services | Subcategories |
| GET | `/master/templates/` | `formtemplates.index` | form_templates | Index |
| GET,POST | `/master/templates/<int:tid>` | `formtemplates.edit` | form_templates | Edit |
| GET,POST | `/master/templates/<int:tid>/heading/<int:hid>` | `formtemplates.heading` | form_templates | Heading |
| POST | `/master/templates/<int:tid>/heading/<int:hid>/delete` | `formtemplates.delete_heading` | form_templates | Delete heading |
| POST | `/master/templates/<int:tid>/heading/<int:hid>/move` | `formtemplates.move_heading` | form_templates | Move heading |
| GET | `/master/templates/<int:tid>/preview` | `formtemplates.preview` | form_templates | Preview |
| GET,POST | `/master/templates/new` | `formtemplates.edit` | form_templates | Edit |
| GET,POST | `/master/vital-categories` | `vitalmaster.categories` | vital_categories | Categories |
| GET,POST | `/master/vital-categories/<int:cid>` | `vitalmaster.categories` | vital_categories | Categories |
| GET,POST | `/master/vital-templates` | `vitalmaster.templates` | vital_templates | Templates |
| GET,POST | `/master/vital-templates/<int:tid>` | `vitalmaster.templates` | vital_templates | Templates |
| GET,POST | `/master/vital-templates/new` | `vitalmaster.templates` | vital_templates | Templates |
| GET,POST | `/master/vitals` | `vitalmaster.params` | vital_params | Params |
| GET,POST | `/master/vitals/<int:pid>` | `vitalmaster.params` | vital_params | Params |
| GET,POST | `/settings/fields` | `settings.fields` | settings | Fields |
| POST | `/settings/fields/reset` | `settings.reset_fields` | settings | Reset fields |
| GET,POST | `/settings/lookups` | `settings.lookups` | settings | Lookups |

#### Nursing

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/notes/nursing` | `notes.nursing` | nursing_notes | Nursing |
| GET | `/nursing/` | `nursing.index` | nursing_triage | Index |
| POST | `/nursing/admission/<int:aid>/arrived` | `nursing.arrived` | nursing_triage | Arrived |
| POST | `/nursing/admission/<int:aid>/orders` | `nursing.execute_orders` | nursing_triage | Execute orders |
| POST | `/nursing/admission/<int:aid>/transfer-request` | `nursing.transfer_request` | nursing_triage | Nurse asks ADT for a transfer from the Nursing IP list (create). |
| GET | `/nursing/ews/` | `ews.board` | nursing_ews | Early Warning board: `area` = ward (the session's nursing station, `station_id`) or er; latest NEWS2, points per parameter, sepsis flag, next observations due / overdue, open alerts; highest risk first. |
| GET,POST | `/nursing/encounter/<int:eid>` | `nursing.record` | nursing_triage | Record a vital-sign set; saving scores NEWS2 and the sepsis screen (`ews.score_set`) and raises an early warning alert when needed. |
| POST | `/nursing/encounter/<int:eid>/allergy` | `nursing.add_allergy` | nursing_triage | Record an allergy from the nursing intake (create): same form and rules as the EMR chart, via `allergies.save_allergy`. |
| POST | `/nursing/encounter/<int:eid>/call` | `nursing.call_token` | nursing_triage | Call this visit's token (create): the nurse calls the patient to the doctor without the EMR consult privilege. |
| POST | `/nursing/encounter/<int:eid>/intake` | `nursing.save_intake` | nursing_triage | Save the visit's structured personal and social history (create): marital status, occupation, smoking, alcohol, substance use, activity and notes; one row per encounter. |
| POST | `/nursing/encounter/<int:eid>/nka` | `nursing.set_nka` | nursing_triage | Record or clear "no known allergies" from the nursing intake (create). |
| GET | `/nursing/templates/` | `assessments.index` | nursing_assessments | Index |
| POST | `/nursing/templates/assessment/<int:aid>/delete` | `assessments.delete` | nursing_assessments | Delete |
| GET,POST | `/nursing/templates/encounter/<int:eid>` | `assessments.record` | nursing_assessments | Record |
| POST | `/nursing/vitals/<int:vid>/delete` | `nursing.delete` | nursing_triage | Delete |
| POST | `/nursing/transfer-request/<int:tid>/cancel` | `nursing.cancel_transfer` | nursing_triage | Cancel the open transfer request (create). |
| GET | `/nursing/assign` | `wardnursing.assign` | nursing_assign | Patient Assignment: the station's admitted patients with their staff nurse; tick and assign / unassign. |
| POST | `/nursing/assign` | `wardnursing.assign_save` | nursing_assign | Assign the ticked patients to a staff nurse (active user of type Nurse) or unassign them (edit). |
| GET | `/nursing/handover` | `wardnursing.handover` | nursing_handover | Shift Handover for a station: each patient's nurse, latest vitals and last shift note. |
| POST | `/nursing/handover/<int:hid>/receive` | `wardnursing.receive` | nursing_my | The incoming nurse acknowledges a handover addressed to her. |
| GET | `/nursing/handover/print` | `wardnursing.handover_print` | nursing_handover | Printable station handover (print, audited). |
| GET | `/nursing/my-patients` | `wardnursing.my_patients` | nursing_my | My Patients: the nurse's assigned patients (landing page at sign-in), shift notes, handover. |
| POST | `/nursing/my-patients/handover` | `wardnursing.hand_over` | nursing_my | Hand the ticked patients to another staff nurse; each needs this shift's note (create). |
| POST | `/nursing/my-patients/notes` | `wardnursing.save_notes` | nursing_my | Save this shift's note (condition, to watch next) for the nurse's patients (create). |
| GET | `/nursing/indent/` | `indent.index` | nursing_indent | Patient indents of the station: its inpatients (New indent), the station's sub-store and recent indents with their replacement requests. |
| GET,POST | `/nursing/indent/new` | `indent.new` | nursing_indent | Indent consumables for an admitted patient (`?aid=`): issued from the station's sub-store first expiry first, charged to the IP account, and a store request to the main store raised for the same items (create). |
| GET | `/nursing/indent/<int:iid>` | `indent.view` | nursing_indent | An indent: items, charges, IP account and replacement request. |
| GET | `/nursing/indent/<int:iid>/print` | `indent.print_slip` | nursing_indent | Printable indent slip (print, audited). |
| GET | `/nursing/io/` | `io.station` | nursing_io | Intake / output per inpatient of the station: this fluid day's intake, output and balance, balance since admission, last entry. |
| GET | `/nursing/io/<int:aid>` | `io.patient` | nursing_io | A patient's intake / output chart for a fluid day (`?date=`): totals, per shift, by kind, entries. |
| POST | `/nursing/io/<int:aid>/record` | `io.record` | nursing_io | Record an intake or output (kind from the list, detail, mL, time measured; after arrival, not in the future) (create). |
| GET | `/nursing/io/<int:aid>/print` | `io.print_day` | nursing_io | Printable intake / output chart for the fluid day (print, audited). |
| POST | `/nursing/io/entry/<int:xid>/delete` | `io.delete` | nursing_io | Remove an entry made in error (soft delete; delete). |
| GET | `/nursing/mar/` | `mar.station` | nursing_mar | MAR station view: each inpatient's doses due now and overdue (last 12 h), the nurse's patients first. |
| GET | `/nursing/mar/<int:aid>` | `mar.patient` | nursing_mar | A patient's medication chart for a day (`?date=`): scheduled doses with their outcome or due / overdue, PRN doses, closed-loop barcode scanner and scan warning log. |
| POST | `/nursing/mar/<int:aid>/scan-check` | `mar.scan_check` | nursing_mar | Verify patient wristband MRN or medicine barcode / GTIN (including GS1 DataMatrix) against the admission's MAR (Five-Rights check), logging every scan and warning (JSON, create). |
| POST | `/nursing/mar/<int:aid>/record` | `mar.record` | nursing_mar | Record a dose: Given (time, dose, route; allergy re-check, five-rights barcode verification / override, reason to override) / Held / Refused (reason) / Missed; PRN when given (create). |
| GET | `/nursing/mar/<int:aid>/print` | `mar.print_day` | nursing_mar | Printable MAR for the day (print, audited). |
| POST | `/nursing/mar/entry/<int:xid>/delete` | `mar.delete` | nursing_mar | Remove a dose entry entered in error (soft delete; delete). |
| GET | `/nursing/verbal/` | `verbal.station` | nursing_verbal | Verbal orders per inpatient of the station: how many wait for the doctor's verification, the last one. |
| GET | `/nursing/verbal/<int:aid>` | `verbal.patient` | nursing_verbal | Take a verbal order for an inpatient (services picker, prescribing form; doctor and read-back required) and the admission's verbal orders. |
| GET | `/nursing/verbal/er/<int:eid>` | `verbal.er_patient` | nursing_verbal | Verbal orders on an open ER visit (form and list). |
| POST | `/nursing/verbal/er/<int:eid>/services` | `verbal.er_services` | nursing_verbal | ER verbal order for services (create): on the ER visit, unbilled (front office, or the IP account at admission). |
| POST | `/nursing/verbal/er/<int:eid>/medicine` | `verbal.er_medicine` | nursing_verbal | ER verbal order for a medicine (create): Pending for the Outpatient Panel; refused once the visit is closed / admitted. |
| POST | `/nursing/verbal/<int:aid>/services` | `verbal.services` | nursing_verbal | Place services on the doctor's verbal order: ordered and charged to the IP account at once, pending verification (create). |
| POST | `/nursing/verbal/<int:aid>/medicine` | `verbal.medicine` | nursing_verbal | Add a medicine on the doctor's verbal order (allergy / interaction checks), to the Inpatient Panel, pending verification (create). |
| GET | `/master/dose-times/` | `martimes.index` | mar_times | Dose Times: administration times per medication frequency (Scheduled / PRN / STAT, every N days). |
| POST | `/master/dose-times/` | `martimes.save` | mar_times | Save the dose times (edit). |
| GET,POST | `/master/dose-times/<int:rid>/locations` | `martimes.locations` | mar_times | A frequency's dose times at chosen locations (edit there; several facilities only). |

#### Personnel

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/doctors/` | `doctors.index` | doctors | Index |
| GET,POST | `/doctors/<int:did>/edit` | `doctors.edit` | doctors | Edit |
| GET,POST | `/doctors/<int:did>/local-fees` | `doctors.local_fees` | doctors | The doctor's fees at one, several or all locations (edit there; several facilities only). |
| GET,POST | `/doctors/<int:did>/link` | `doctors.link` | doctors | Attach an older, unlinked doctor profile to a Doctor / Non MD employee. |
| GET,POST | `/doctors/new` | `doctors.create` | doctors | Add a doctor: pick a Doctor / Non MD employee (or enter a new one) and fill in the schedule. |
| GET | `/employees/` | `employees.index` | employees | Index |
| GET,POST | `/employees/<int:eid>/edit` | `employees.edit` | employees | Edit; shows the practising licences (history, status, specialty note) |
| GET | `/employees/licences/` | `licences.index` | employees | Licensed staff (Doctor, Non MD, Nurse) needing attention (expired, missing, expiring) or `?show=all`; licence settings |
| POST | `/employees/licences/employee/<int:uid>` | `licences.add` | employees | Record a licence / renewal (edit): authority, licence_no, classification, specialty, valid_from, valid_to (required); a number held by someone else is refused |
| POST | `/employees/licences/<int:lid>/remove` | `licences.remove` | employees | Remove a licence entered in error (edit; kept inactive) |
| POST | `/employees/licences/settings` | `licences.save_settings` | employees | require_doctor_licence, licence_warn_days (7–365) (edit) |
| GET,POST | `/employees/new` | `employees.create` | employees | Create |

#### Pharmacy

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/pharmacy/` | `pharmacy.index` | pharmacy_op | Index |
| GET | `/pharmacy/bill/<int:bid>` | `pharmacy.view` | pharmacy_op | View |
| POST | `/pharmacy/bill/<int:bid>/cancel` | `pharmacy.cancel_view` | pharmacy_op | Cancel view |
| POST | `/pharmacy/bill/<int:bid>/discount` | `pharmacy.discount` | pharmacy_op | Discount |
| POST | `/pharmacy/bill/<int:bid>/pay` | `pharmacy.pay` | pharmacy_op | Pay |
| GET | `/pharmacy/bill/<int:bid>/print` | `pharmacy.print_bill` | pharmacy_op | Print bill |
| GET,POST | `/pharmacy/encounter/<int:eid>` | `pharmacy.dispense` | pharmacy_op | Dispense |
| GET | `/pharmacy/encounter/<int:eid>/prescription` | `pharmacy.prescription_print` | pharmacy_op | The visit's prescription, printed by the pharmacist from the Outpatient Panel. |
| GET | `/pharmacy/ip/` | `ippharmacy.index` | pharmacy_ip | Index |
| GET,POST | `/pharmacy/ip/admission/<int:eid>` | `ippharmacy.dispense` | pharmacy_ip | The doctor's medicine orders for an inpatient, issued onto the running IP account. |
| GET | `/pharmacy/ip/admission/<int:eid>/prescription` | `ippharmacy.prescription_print` | pharmacy_ip | The visit's prescription, printed by the pharmacist from the Inpatient Panel. |
| GET | `/pharmacy/ip/bill/<int:bid>` | `ippharmacy.view` | pharmacy_ip | View |
| POST | `/pharmacy/ip/bill/<int:bid>/cancel` | `ippharmacy.cancel_view` | pharmacy_ip | Cancel view |
| POST | `/pharmacy/ip/bill/<int:bid>/discount` | `ippharmacy.discount` | pharmacy_ip | Discount |
| POST | `/pharmacy/ip/bill/<int:bid>/pay` | `ippharmacy.pay` | pharmacy_ip | Pay |
| GET | `/pharmacy/ip/bill/<int:bid>/print` | `ippharmacy.print_bill` | pharmacy_ip | Print bill |
| POST | `/pharmacy/ip/line/<int:line_id>/return` | `ippharmacy.return_line` | pharmacy_ip | Return a medicine issued onto the IP account (before the final bill): stock back, the order pending again. |
| POST | `/pharmacy/ip/medication/<int:mid>/not-dispensed` | `ippharmacy.not_dispensed` | pharmacy_ip | Not dispensed |
| POST | `/pharmacy/ip/medication/<int:mid>/pending` | `ippharmacy.to_pending` | pharmacy_ip | To pending |
| GET,POST | `/pharmacy/ip/patient/<int:pid>` | `ippharmacy.issue` | pharmacy_ip | Issue |
| GET | `/pharmacy/ip/patient/<int:pid>/allergies` | `ippharmacy.allergies` | pharmacy_ip | The patient's allergies, read-only, for the pharmacists (each panel has its own URL and privilege). |
| GET,POST | `/pharmacy/ip/store` | `ippharmacy.store` | pharmacy_ip | Store |
| GET, POST | `/pharmacy/verification/` | `clinpharm.index` | pharmacy_verify (view; POST edit) | Medication verification queue (Waiting – IP first, minutes waiting, STAT / high-alert / LASA –, Clarification needed, Rejected, Verified today); POST switches `require_rx_verification` (CP1). |
| GET, POST | `/pharmacy/verification/<int:mid>` | `clinpharm.verify` | pharmacy_verify (view; POST verify) | Review a medicine order (allergies, overrides on record, other active medicines, weight, latest creatinine); Verified / Clarification needed / Rejected (note unless verified) with an optional intervention; *Save & next* (CP1). |
| POST | `/pharmacy/verification/intervention/<int:iid>/response` | `clinpharm.response` | pharmacy_verify (verify) | Record the prescriber's response (Accepted / Declined) to an intervention (CP1). |
| GET | `/pharmacy/verification/interventions` | `clinpharm.interventions` | pharmacy_verify (view) | Interventions in a period by type with the acceptance rate (CP1). |
| GET | `/pharmacy/verification/own-medicines` | `clinpharm.pom` | pharmacy_verify (view) | Patient's own medicines: Waiting / Held / Returned or destroyed (CP2). |
| POST | `/pharmacy/verification/own-medicines/<int:iid>/verify` | `clinpharm.pom_verify` | pharmacy_verify (verify) | Pharmacist check: Verified (checks ticked, storage, not expired; a continued medicine becomes an IP medication supplied by the patient) or Rejected (note) (CP2). |
| POST | `/pharmacy/verification/own-medicines/<int:iid>/dispose` | `clinpharm.pom_dispose` | pharmacy_verify (verify) | Returned to patient (receiver) or Destroyed (witness = another user); stops the continued order (CP2). |
| GET, POST | `/emr/own-medicines/admission/<int:aid>` | `pom.admission` | emr_patients (view; POST consult) | The admission's own medicines (admission reconciliation): the doctor records drug, strength, form, dose, quantity, expiry, condition and Continue / Hold / Stop (CP2). |
| POST | `/emr/own-medicines/item/<int:iid>/decision` | `pom.decide` | emr_patients (consult) | Change the decision before the pharmacist's check (CP2). |
| GET | `/pharmacy/controlled/` | `controlled.index` | controlled_drugs (view) | Controlled-drug register of a store and item read from `stock_moves` (running balance vs stock on hand), recent counts and wastage (CP3). |
| POST | `/pharmacy/controlled/wastage` | `controlled.wastage` | controlled_drugs (create) | Witnessed wastage of an issued controlled medicine (amount, reason, optional patient MRN, witness = another user) (CP3). |
| POST | `/pharmacy/controlled/count` | `controlled.count` | controlled_drugs (create) | Shift count signed by a witness; a difference from the stock on hand needs a note (CP3). |
| GET | `/pharmacy/compounding/` | `compound.index` | pharmacy_compounding (view) | Compounding orders (open or by status) and the new IV admixture form (CP4). |
| POST | `/pharmacy/compounding/iv` | `compound.iv_new` | pharmacy_compounding (create) | IV admixture for an admitted patient's active IV medication (diluent, final volume, rate / time, stability hours) (CP4). |
| GET | `/pharmacy/compounding/<int:cid>` | `compound.view` | pharmacy_compounding (view) | Order with computed TPN / IV figures and the steps (CP4). |
| POST | `/pharmacy/compounding/<int:cid>/step` | `compound.step` | pharmacy_compounding (create; verify / release actions) | verify (note required with warnings) → prepare (ingredients and lots) → release (checked by another person; beyond-use date) / cancel (reason) (CP4). |
| GET | `/pharmacy/compounding/<int:cid>/label` | `compound.label` | pharmacy_compounding (view) | Label of a released preparation (audited) (CP4). |
| GET, POST | `/emr/tpn/admission/<int:aid>` | `tpndoc.order` | emr_patients (view; POST consult) | The doctor's TPN order per kg (weight, fluid, macronutrients, electrolytes, line, hours) with computed figures and warnings (CP4). |
| GET, POST | `/emr/pca/admission/<int:aid>` | `pcadoc.order` | emr_patients (view; POST consult) | PCA order (drug, concentration, bolus, lockout, basal, 1 h / 4 h limit checked against what the lockout allows, loading dose); one active (CP5). |
| POST | `/emr/pca/<int:pid>/stop` | `pcadoc.stop` | emr_patients (consult) | Stop the PCA with a reason (CP5). |
| GET | `/nursing/pca/` | `pcanurse.index` | nursing_mar (view) | Active PCAs with the last observation and alerts (CP5). |
| GET, POST | `/nursing/pca/<int:pid>` | `pcanurse.chart` | nursing_mar (view; POST create) | PCA monitoring chart (pain, POSS sedation, RR, SpO2, attempts / delivered, amount used) with computed alerts (CP5). |
| GET | `/pharmacy/stewardship/` | `amr.queue` | pharmacy_verify (view) | Restricted antimicrobials waiting for approval, antimicrobial orders due for the 72-hour review, recent decisions (CP5). |
| POST | `/pharmacy/stewardship/<int:mid>` | `amr.decide` | pharmacy_verify (approve) | Approval (Approved / Declined + indication) or 72-hour review (Continue / De-escalate / IV to oral / Stop recommended) (CP5). |
| GET, POST | `/pharmacy/adr/` | `adr.reports` | pharmacy_verify (view; POST verify) | ADR reports with the Saudi Vigilance fields (suspect medicine, reaction, onset, seriousness, outcome, action, WHO-UMC causality) (CP5). |
| POST | `/pharmacy/adr/<int:rid>/sent` | `adr.sent` | pharmacy_verify (verify) | Mark an ADR report as sent to the SFDA with the reference (CP5). |
| POST | `/pharmacy/medication/<int:mid>/not-dispensed` | `pharmacy.not_dispensed` | pharmacy_op | Not dispensed |
| POST | `/pharmacy/medication/<int:mid>/pending` | `pharmacy.to_pending` | pharmacy_op | To pending |
| GET | `/pharmacy/patient/<int:pid>/allergies` | `pharmacy.allergies` | pharmacy_op | The patient's allergies, read-only, for the pharmacists (each panel has its own URL and privilege). |
| GET,POST | `/pharmacy/store` | `pharmacy.store` | pharmacy_op | Store |

#### Quality & Safety

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/quality/incidents/` | `incidents.index` | incidents | Incident reports: `status` (open / Reported / Under investigation / Closed / Rejected / all), `category`, `harm`, `kind`, `sentinel`, `q`; counts, RCA and actions overdue. |
| GET | `/quality/incidents/<int:iid>` | `incidents.view` | incidents | One report: details, investigation, analysis, actions, closure (viewing is logged). |
| POST | `/quality/incidents/<int:iid>/investigate` | `incidents.investigate` | incidents | Start / update the investigation (investigate): investigator_id, kind, category, harm, sentinel; RCA due 45 days after the report for sentinel events. |
| POST | `/quality/incidents/<int:iid>/analysis` | `incidents.analysis` | incidents | Contributing factors and root cause (investigate). |
| POST | `/quality/incidents/<int:iid>/actions` | `incidents.add_action` | incidents | Add a corrective / preventive action (investigate): kind, action, owner, due_date. |
| POST | `/quality/incidents/action/<int:aid>/status` | `incidents.action_status` | incidents | Mark an open action Done / Cancelled with a note (investigate). |
| POST | `/quality/incidents/<int:iid>/close` | `incidents.close` | incidents | Close (close): closure_summary, lessons; needs the investigation, no open actions, and for sentinel / moderate+ harm the factors and root cause. |
| POST | `/quality/incidents/<int:iid>/reject` | `incidents.reject` | incidents | Reject with a reason (close). |
| GET | `/quality/incidents/<int:iid>/print` | `incidents.print_view` | incidents | A4 print of the report (print; audited). |
| GET | `/quality/infection/` | `infection.index` | infection_control | Active isolations (where the patient is now) and those ended in the last 30 days. |
| POST | `/quality/infection/isolate` | `infection.isolate_mrn` | infection_control | Start isolation from the Infection Control list by mrn, kind, reason (isolate). |
| GET | `/quality/infection/hai` | `infection.hai` | infection_control | HAI log by onset date: `from`, `to`, `status`; hospital day of onset (present on admission when day ≤ 2). |
| POST | `/quality/infection/hai/new` | `infection.hai_new` | infection_control | Log a suspected HAI (hai): mrn, kind, onset_date, organism, device, notes; the admission covering the onset (or 30 days after discharge); ward copied. |
| POST | `/quality/infection/hai/<int:hid>/status` | `infection.hai_status` | infection_control | Confirm / rule out a suspected case with the basis (hai). |
| GET | `/quality/kpis/` | `kpis.index` | quality_kpis | Quality KPIs for `from` – `to`: safety, infection, timely response, outcomes; numerator, denominator, formula. |
| GET | `/privacy/` | `privacy.index` | privacy_consents | Privacy Consents: counts (informed under the notice in use / an older version / never), recently recorded, withdrawals in 90 days; `mrn` opens a patient. |
| GET | `/privacy/patient/<int:pid>` | `privacy.patient` | privacy_consents | The patient's decisions in force per purpose, the record form (record), earlier records. |
| POST | `/privacy/patient/<int:pid>/record` | `privacy.record` | privacy_consents | Record the active notice (record): `decision_<purpose_id>` Given / Declined for each optional purpose, method, given_by (+ guardian_name), confirm; supersedes the rows in force. |
| POST | `/privacy/consent/<int:cid>/withdraw` | `privacy.withdraw` | privacy_consents | Withdraw a Given optional consent in force (record): reason. |
| GET | `/privacy/patient/<int:pid>/print` | `privacy.print_form` | privacy_consents | Bilingual notice and consent form with the choices on record (print; audited). |
| GET | `/privacy/patient/<int:pid>/export` | `privacy.export` | privacy_consents | The patient's data as a JSON download – every `merge.MOVE` table except incidents (export; audited `privacy_export`). |
| GET | `/privacy/notice` | `privacy.notice_view` | privacy_notice | The notice in use (English / Arabic), purposes with legal basis, versions with patients recorded. |
| POST | `/privacy/notice/publish` | `privacy.publish` | privacy_notice | Publish title, body, body_ar as a new version (edit); unchanged text is refused. |
| POST | `/privacy/purposes` | `privacy.save_purposes` | privacy_notice | Save purposes (`name_<id>`, `name_ar_<id>`, `basis_<id>`, `active_<id>`) and add `new_name` / `new_basis` (edit); basis Consent = optional. |
| GET | `/privacy/retention/` | `retention.index` | privacy_retention | Retention schedule (period, unit, basis, on) with what is due now (dry run), inactive patients past the period with why each is kept, holds, runs. |
| POST | `/privacy/retention/rules` | `retention.save_rules` | privacy_retention | Save `period_<key>`, `unit_<key>`, `basis_<key>`, `active_<key>` (edit); switching on needs a basis. |
| POST | `/privacy/retention/run` | `retention.apply_run` | privacy_retention | Apply the rules switched on (run): anonymise inactive patients, clear old NPHIES bodies, delete old sign-in attempts and downtime files; audited `retention_run`. |
| POST | `/privacy/retention/hold` | `retention.hold` | privacy_retention | Place a retention hold on mrn with reason (edit). |
| POST | `/privacy/retention/hold/<int:pid>/release` | `retention.release` | privacy_retention | Release a retention hold (edit). |
| GET | `/downtime/` | `downtime.index` | downtime | Downtime View: inpatients (by `station`) and open ER visits (`station=ER`) with location, allergies, isolation, active medicines, diagnoses, last vitals, results of 72 h. |
| GET | `/downtime/print` | `downtime.print_view` | downtime | The same sheet to print (print; audited). |
| GET | `/downtime/snapshot` | `downtime.download` | downtime | The sheet as one self-contained HTML download (print; audited `downtime_snapshot`). |
| GET | `/admin/recovery/` | `dr.index` | dr_backup | Backup & Recovery: newest bundle age against `HMS_DR_INTERVAL_HOURS`, bundle folder, key source, bundles (size, patients, audit entries, code commit), recent runs, restore notice when this server was restored. |
| POST | `/admin/recovery/run` | `dr.run_now` | dr_backup | Write a recovery bundle now (run; `dr_bundles` row, audited `dr_bundle`). |
| POST | `/admin/recovery/dismiss` | `dr.dismiss` | dr_backup | Stop showing the restore notice to users (edit; audited `dr_banner_dismissed`). |
| GET | `/admin/jobs/` | `jobs.index` | jobs | Scheduled Jobs: worker heartbeat, jobs (interval, on / off, next and last run), recent runs. |
| POST | `/admin/jobs/save` | `jobs.save` | jobs | Save `every_<key>` (5 min – 7 days) and `active_<key>` (edit; audited `jobs_settings`). |
| GET | `/admin/hl7/` | `hl7.index` | hl7 | Interfaces (HL7): channels (from `HMS_HL7_CHANNELS`) with message counts per status, messages (`status`, `channel`; newest 200). |
| GET | `/admin/hl7/<int:mid>` | `hl7.view` | hl7 | One message: status, attempts, ACK, segments (holds patient data; audited `view`). |
| POST | `/admin/hl7/<int:mid>/resend` | `hl7.resend` | hl7 | Put a Failed / Error / Skipped message back to Pending (resend; audited `hl7_resend`). |
| POST | `/admin/hl7/<int:mid>/skip` | `hl7.skip` | hl7 | Skip a Pending / Error / Failed message with `reason` (resend; audited `hl7_skip`). |
| POST | `/admin/jobs/<key>/run` | `jobs.run_now` | jobs | Run a job now under its lease (run; refused while a worker holds it; audited `job_run_now`). |
| GET | `/quality/kpis/print` | `kpis.print_view` | quality_kpis | Print of the KPIs (print; audited). |

#### Reports & BI

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/reports/` | `reports.overview` | bi_overview | Executive summary KPIs across visits, occupancy, ALOS, ER waits, revenue and IVF outcomes (`from`, `to`). |
| GET | `/reports/print` | `reports.overview_print` | bi_overview | Printable A4 executive summary brief (print, audited). |
| GET | `/reports/occupancy` | `reports.occupancy` | bi_occupancy | Bed occupancy, ALOS, 30-day readmissions and in-hospital mortality (`format=csv` export). |
| GET | `/reports/occupancy/print` | `reports.occupancy_print` | bi_occupancy | Printable bed occupancy & ALOS report (print, audited). |
| GET | `/reports/er` | `reports.er` | bi_er | ER waiting times to triage and doctor vs triage targets, ER stay and dispositions (`format=csv` export). |
| GET | `/reports/er/print` | `reports.er_print` | bi_er | Printable ER waiting times report (print, audited). |
| GET | `/reports/revenue` | `reports.revenue` | bi_revenue | Revenue by bill type, payer, insurer and department, cash & refunds by payment mode (`format=csv` export). |
| GET | `/reports/revenue/print` | `reports.revenue_print` | bi_revenue | Printable revenue & collections report (print, audited). |
| GET | `/reports/ivf` | `reports.ivf` | bi_ivf | IVF outcomes by cycle type and female age group, embryo disposition (`format=csv` export). |
| GET | `/reports/ivf/print` | `reports.ivf_print` | bi_ivf | Printable IVF outcomes report (print, audited). |
| GET,POST | `/reports/bi/builder` | `bi.builder` | bi_builder (view) + the dataset's menu view; csv needs export | R-1 report builder: dataset (visits, admissions, bills, orders, appointments, prescriptions), group-by + measures or listed columns, filters, period, sort, limit ≤ 5000; SQL from the catalogue only, values as parameters; MRN / name / phone need bi_builder confidential; ?rid= runs a saved (own or shared) report; format=csv (formula-safe, audited) / print (audited). |
| POST | `/reports/bi/builder/save` | `bi.save` | bi_builder (create) | Save the definition (private, or shared with report users); only the owner updates it. |
| POST | `/reports/bi/builder/<int:rid>/delete` | `bi.delete` | bi_builder (edit) | Delete an own saved report. |
| GET | `/reports/bi/moh` | `bi.moh` | bi_moh (view) | R-2 MOH statistical returns by month. |
| POST | `/reports/bi/moh/prepare` | `bi.moh_prepare` | bi_moh (create) | Prepare / recompute a started month's return while Draft (beds, bed-days, inpatient days, admissions, discharges, deaths < / ≥ 48 h, ALOS, occupancy, turnover, gross / net death rate, OP new / follow-up, ER, operations, deliveries, CS rate, births, LBW, lab / radiology tests). |
| GET | `/reports/bi/moh/<int:rid>` | `bi.moh_view` | bi_moh (view); csv / print need print | The return with how each figure is counted; format=csv / print (audited). |
| POST | `/reports/bi/moh/<int:rid>/approve` | `bi.moh_approve` | bi_moh (approve) | Approve after the month ends, by someone other than the preparer; the figures are frozen. |
| POST | `/reports/bi/moh/<int:rid>/submit` | `bi.moh_submit` | bi_moh (approve) | Record the MOH submission reference of an approved return. |

#### Service Management

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/cardiology/` | `cardiology.worklist` | card_worklist | Worklist |
| GET | `/cardiology/authorise` | `cardiology.authorise` | card_authorise | Authorise |
| GET,POST | `/cardiology/authorise/<int:rid>` | `cardiology.authorise_result` | card_authorise | Authorise result |
| POST | `/cardiology/order/<int:oid>/<step>` | `cardiology.step` | card_worklist | Step |
| GET,POST | `/cardiology/report/<int:oid>` | `cardiology.report` | card_worklist | Report |
| GET | `/cardiology/report/<int:oid>/print` | `cardiology.print_report` | card_worklist | Print report |
| POST | `/critical/<int:aid>/notify` | `critical.notify` | lab_critical | Notify |
| GET | `/critical/lab` | `critical.lab_list` | lab_critical | Lab list |
| GET,POST | `/lab/acceptance` | `lab.acceptance` | lab_acceptance | Acceptance |
| GET | `/lab/authorise` | `lab.authorise` | lab_authorise | Authorise |
| GET,POST | `/lab/authorise/<int:rid>` | `lab.authorise_result` | lab_authorise | Authorise result |
| GET,POST | `/service/lab/donor-tests/` | `bblab.index` | lab_donor_tests | Blood donors' tests by donation number: tabs To receive / To result / To authorise / Done; POST receives tubes (`cid` ticks or scanned `din`, `edit`). |
| GET,POST | `/service/lab/donor-tests/<int:cid>` | `bblab.entry` | lab_donor_tests | Enter ABO / Rh and infection results (`edit`, tube received, setting *Laboratory*); saved as Entered; reactive / indeterminate need `confirm_<test>`. |
| POST | `/service/lab/donor-tests/<int:cid>/authorise` | `bblab.authorise` | lab_donor_tests | A second lab user (`authorise`, not who entered) authorises the entered results and grouping, or `choice=return` with `note` (optionally only `rid` results / `grouping=1`) for correction. |
| GET | `/service/lab/crossmatch/` | `bbxlab.index` | lab_crossmatch | Patients' blood bank samples and cross-matches: tabs To result / To authorise / Done. |
| GET,POST | `/service/lab/crossmatch/<int:rid>` | `bbxlab.entry` | lab_crossmatch | Enter sample group / Rh / antibody screen and cross-match results (`edit`, setting *Laboratory*; Entered). |
| POST | `/service/lab/crossmatch/<int:rid>/authorise` | `bbxlab.authorise` | lab_crossmatch | A second lab user (`authorise`) authorises the entered results (historical group re-checked; incompatible frees the unit) or `choice=return` with `note`. |
| GET,POST | `/lab/collection` | `lab.collection` | lab_collection | Collection |
| GET,POST | `/lab/dispatch` | `lab.dispatch` | lab_dispatch | Dispatch |
| GET | `/lab/labels` | `lab.labels` | lab_collection | Sample labels after collection: `ids=`, `copies=` 1–4; sample number as a Code 128 barcode, label size from Diagnostics Setup (print, audited per sample). |
| GET | `/lab/sample/<int:sid>/label` | `lab.sample_label` | lab_collection | Reprint one sample's label (Sample Log), `copies=` (print, audited). |
| GET | `/lab/rejections` | `lab.rejections` | lab_rejections | Sample rejection statistics for samples collected `from`–`to` (default this month): `reason`, `sample_type`, `collector`, `visit`, `stage` filters; rates by reason, type, collector, visit, stage and day / month; rejected sample list; `format=csv` downloads the list. |
| GET | `/lab/rejections/print` | `lab.rejections_print` | lab_rejections | Printable rejection statistics, same filters (print, audited). |
| GET,POST | `/lab/result/<int:oid>` | `lab.entry` | lab_results | Entry |
| POST | `/lab/result/<int:oid>/reject-sample` | `lab.reject_accepted` | lab_results | Found at result entry (clotted, haemolysed…): reject the accepted sample; its tests are collected again. |
| GET | `/lab/results` | `lab.results` | lab_results | Results |
| POST | `/lab/sample/<int:sid>/reject` | `lab.reject` | lab_acceptance | Reject |
| GET | `/lab/samples` | `lab.sample_log` | lab_samplelog | Sample log |
| GET | `/lab/samples/<int:sid>` | `lab.sample_view` | lab_samplelog | Sample view |
| GET | `/service/pathology/` | `pathology.index` | histopathology (view) | Orders to accession (billed Histopathology / Cytology services without a case), open cases by status with turnaround, blocks / slides on loan. (HP) |
| GET, POST | `/service/pathology/accession/<int:oid>` | `pathology.accession` | histopathology (create) | Receive the specimen: case number (S… surgical / C… cytology), part A (site, container, fixative, fixation start), clinical history, OT case link. (HP) |
| GET | `/service/pathology/<int:cid>` | `pathology.view` | histopathology (view) | Case: specimens, gross and blocks, bench steps, slides, frozen sections, report, addenda, archive and loans. (HP) |
| POST | `/service/pathology/<int:cid>/specimen` | `pathology.add_specimen` | histopathology (create) | Add a part (B, C …). (HP) |
| POST | `/service/pathology/<int:cid>/gross` | `pathology.gross` | histopathology (create) | Gross description and the blocks cut per part (routine H&E slide per new block). (HP) |
| POST | `/service/pathology/<int:cid>/step/<step>` | `pathology.bench_step` | histopathology (create) | processing (Grossed → Processing; cytology from Received) / slides (Processing → Slides ready, requested slides ready). (HP) |
| POST | `/service/pathology/<int:cid>/slide` | `pathology.add_slide` | histopathology (create) | Request a slide: special stain, IHC, recut (on a block) or a cytology smear. (HP) |
| POST | `/service/pathology/<int:cid>/slide/<int:sid>/ready` | `pathology.slide_ready` | histopathology (create) | Mark a requested slide ready. (HP) |
| POST | `/service/pathology/<int:cid>/archive` | `pathology.archive` | histopathology (create) | Archive locations of the blocks and slides. (HP) |
| POST | `/service/pathology/<int:cid>/frozen` | `pathology.frozen` | histopathology (create) | Frozen section received / reported (diagnosis, given to; minutes taken). (HP) |
| POST | `/service/pathology/<int:cid>/report` | `pathology.report` | histopathology (create; sign-out authorise) | Save the report draft (microscopy, diagnosis, synoptic fields, cytology adequacy / Bethesda category); `action=sign_out` writes the authorised one-level `diag_results` (EMR). (HP) |
| POST | `/service/pathology/<int:cid>/addendum` | `pathology.addendum` | histopathology (authorise) | After sign-out: addendum or amended report (reason required; previous diagnosis kept); the EMR result is updated. (HP) |
| POST | `/service/pathology/<int:cid>/loan` | `pathology.loan` | histopathology (create) | Lend blocks / slides or record their return. (HP) |
| GET | `/service/pathology/<int:cid>/print` | `pathology.print_report` | histopathology (print) | Signed-out histopathology / cytology report with addenda (audited). (HP) |
| POST | `/service/pathology/<int:cid>/review` | `pathology.review` | histopathology (authorise) | Second pathologist's review: Agree / Disagree with a note; a malignant case needs Agree by another pathologist before sign-out (HP2). |
| POST | `/service/pathology/<int:cid>/call` | `pathology.call` | histopathology (create) | Critical / unexpected finding call with read-back; required before sign-out of an unexpected finding (HP2). |
| POST | `/service/pathology/<int:cid>/image` | `pathology.add_image` | histopathology (create) | Gross / microscopy photo (JPG, PNG, WEBP) on the case and the printed report (HP2). |
| GET | `/service/pathology/image/<int:iid>` | `pathology.image` | histopathology (view) | Serve a case image (HP2). |
| GET, POST | `/service/pathology/cancer` | `pathology.cancer` | histopathology (view; create to record) | Cancer case log (Saudi Cancer Registry notification, ICD-O-3) and tumour board decisions; ?format=csv export (audited) (HP2). |
| GET | `/service/pathology/turnaround` | `pathology.turnaround` | histopathology (view) | Working-day turnaround against the targets: overdue open cases and % within target per month (HP2). |
| GET | `/oncology/` | `onc.index` | oncology (view) | Oncology episodes (status / search) and cycles waiting for verification or administration (ONC). |
| GET, POST | `/oncology/new` | `onc.create` | oncology (create) | Open an episode for a patient (MRN), optionally from a pathology cancer case (ICD-O-3). |
| GET | `/oncology/<int:eid>` | `onc.view` | oncology (view) | Episode: staging, regimens and cycles, cumulative doses, oral chemotherapy, toxicity, response. |
| POST | `/oncology/<int:eid>/staging` | `onc.staging` | oncology (edit) | TNM (AJCC 8th), stage group, ECOG, intent, MDT decision, status. |
| POST | `/oncology/<int:eid>/plan` | `onc.plan` | oncology (create) | Start a regimen (one active plan per episode). |
| POST | `/oncology/plan/<int:pid>/stop` | `onc.stop_plan` | oncology (edit) | Stop the regimen with a reason. |
| GET, POST | `/oncology/plan/<int:pid>/cycle` | `onc.order_cycle` | oncology (create) | Order the next cycle: BSA (Mosteller), CrCl (Cockcroft–Gault, µmol/L), Calvert carboplatin, rounding, cap, cumulative limit, labs within 72 h and criteria, consent; drugs become medication orders on the open visit. |
| POST | `/oncology/plan/<int:pid>/delay` | `onc.delay` | oncology (create) | Record a cycle delay with the reason. |
| GET | `/oncology/cycle/<int:cid>` | `onc.cycle` | oncology (view) | Cycle: doses (hidden from the verifying pharmacist until checked), administrations. |
| POST | `/oncology/cycle/<int:cid>/verify` | `onc.verify` | oncology (verify) | Pharmacist's independent double check (BSA and chemotherapy doses within 5 %, not the prescriber); medications Verified. |
| POST | `/oncology/cycle/<int:cid>/cancel` | `onc.cancel` | oncology (edit) | Cancel a cycle not yet given (reason); its medications are stopped. |
| POST | `/oncology/cycle/<int:cid>/give/<int:did>` | `onc.give` | oncology (administer) | Bedside administration of a drug line on a cycle day with a second licensed person and the six checks; vesicant / intrathecal checks. |
| POST | `/oncology/<int:eid>/education` | `onc.education` | oncology (create) | Oral chemotherapy education checklist (every point required). |
| POST | `/oncology/<int:eid>/adherence` | `onc.adherence` | oncology (create) | Oral chemotherapy adherence: missed doses and reason. |
| POST | `/oncology/<int:eid>/toxicity` | `onc.toxicity` | oncology (create) | Adverse event with its CTCAE v5 grade (grade ≥ 3 prompts delay / reduction). |
| POST | `/oncology/<int:eid>/response` | `onc.response` | oncology (edit) | RECIST 1.1 response assessment. |
| GET | `/oncology/<int:eid>/print` | `onc.print_summary` | oncology (print) | Treatment summary print (audited). |
| GET, POST | `/oncology/regimens` | `onc.regimens` | oncology (view; edit to change) | Regimen library: regimens, drug lines (dose basis, route, days, cap, lifetime limit, vesicant), active flag. |
| GET | `/service/microbiology/` | `micro.index` | microbiology (view) | Culture orders to receive (billed Microbiology services without a case) and cases by status. (MB) |
| GET, POST | `/service/microbiology/receive/<int:oid>` | `micro.receive` | microbiology (create) | Receive the specimen (type, source): MB case number. (MB) |
| GET | `/service/microbiology/<int:cid>` | `micro.view` | microbiology (view) | Case: Gram stain, culture, isolates with susceptibility, report buttons. (MB) |
| POST | `/service/microbiology/<int:cid>/work` | `micro.work` | microbiology (create) | Gram stain, no-growth hours, comment (Received → Incubating). (MB) |
| POST | `/service/microbiology/<int:cid>/isolate` | `micro.add_isolate` | microbiology (create) | Add an isolate: organism, colony count, significance, alert markers. (MB) |
| POST | `/service/microbiology/<int:cid>/isolate/<int:iid>/ast` | `micro.ast` | microbiology (create) | Susceptibility per antibiotic (S / I / R, method, zone / MIC, report to clinician). (MB) |
| POST | `/service/microbiology/<int:cid>/report/<kind>` | `micro.report` | microbiology (authorise) | preliminary (positive blood / CSF needs the clinician informed) / final report into the order's authorised `diag_results` (EMR). (MB) |
| GET, POST | `/service/microbiology/setup` | `micro.setup` | microbiology (view; POST authorise) | Organism and antibiotic lists: add, activate / deactivate. (MB) |
| GET | `/service/microbiology/antibiogram` | `micro.antibiogram` | microbiology or infection_control (view; shared) | Cumulative antibiogram (CLSI M39 first isolate per patient per organism, % susceptible, < 30 isolates flagged; setting / specimen filters; `format=csv`, audited). (MB) |
| GET | `/service/microbiology/alerts` | `micro.alerts` | microbiology or infection_control (view; shared) | Reported isolates with an alert marker (MRSA, VRE, ESBL, carbapenemase …). (MB) |
| GET | `/service/microbiology/<int:cid>/print` | `micro.print_report` | microbiology (print) | Preliminary / final microbiology report (reported antibiotics only; audited). (MB) |
| POST | `/service/microbiology/<int:cid>/amend` | `micro.amend` | microbiology (authorise) | Reopen a final report for amendment with a reason; the next final is issued as Amended (MB2). |
| POST | `/service/microbiology/<int:cid>/reading` | `micro.reading` | microbiology (create) | Daily reading (no growth / growth seen / positive flag / subcultured), optionally of a bottle; a positive flag sets the bottle's time (MB2). |
| POST | `/service/microbiology/<int:cid>/bottle` | `micro.bottle` | microbiology (create) | Add a blood culture bottle (aerobic / anaerobic / paediatric, site, loaded) or close it as no growth (MB2). |
| POST | `/service/microbiology/<int:cid>/call` | `micro.call` | microbiology (create) | Critical result call: clinician, result given, read back required (MB2). |
| GET | `/mortuary/` | `mortuary.index` | mortuary (view) | Fridge slots; deaths to register (ER Deceased, IP discharge Death, neonatal death, ICU / NICU Died, patients marked Deceased, without a record) and deaths by tab. (MO) |
| GET, POST | `/mortuary/register` | `mortuary.register` | mortuary (create) | Register a death (`pid` or `mrn` for brought in dead): time, place, medico-legal; sets the patient Deceased. (MO) |
| GET | `/mortuary/<int:did>` | `mortuary.view` | mortuary (view) | Death record: certificate, police / autopsy, body. (MO) |
| POST | `/mortuary/<int:did>/certify` | `mortuary.certify` | mortuary (verify) | Medical certificate of cause of death (Part I a–d with intervals and ICD-10 codes checked, Part II, manner, pregnancy status, certifying doctor, medico-legal police report); a correction needs a reason (kept). (MO) |
| POST | `/mortuary/<int:did>/legal` | `mortuary.legal` | mortuary (edit) | Lift the police hold (reference) or record the autopsy (Not required / Requested / Done + findings). (MO) |
| POST | `/mortuary/<int:did>/receive` | `mortuary.receive` | mortuary (create) | Receive the body: tag number, free fridge slot, identified by, belongings. (MO) |
| POST | `/mortuary/<int:did>/move` | `mortuary.move` | mortuary (edit) | Move the body to another free slot (washing / preparation note). (MO) |
| POST | `/mortuary/<int:did>/release` | `mortuary.release` | mortuary (release) | Release to family / funeral service / police / another facility (receiver's name, relation, ID, phone); refused with a police hold, a requested autopsy or (natural deaths) no certificate. (MO) |
| GET | `/mortuary/<int:did>/certificate` | `mortuary.certificate` | mortuary (print) | Bilingual medical certificate of cause of death (audited). (MO) |
| GET | `/mortuary/<int:did>/tag` | `mortuary.tag` | mortuary (print) | Body identification tag with the tag number as Code 128 (audited). (MO) |
| GET, POST | `/mortuary/slots` | `mortuary.slots` | mortuary (view; POST edit) | Fridge slots: add, activate / deactivate (not while occupied). (MO) |
| GET | `/mortuary/report` | `mortuary.report` | mortuary (view) | Deaths in a period by place, manner and underlying cause; `format=csv` (audited). (MO) |
| GET | `/records/` | `mr.index` | medical_records (view) | Chart deficiencies (computed: visit without diagnosis, note pending verification, summary not verified, discharged without diagnosis, verbal order, death not certified) by doctor; delinquent after 30 days; `doctor_id` filter. (MR) |
| GET | `/records/coding` | `mr.coding` | medical_records (view) | Coding queue: closed OP / ER visits and discharged admissions of the last 90 days, to code / coded. (MR) |
| GET, POST | `/records/coding/<int:eid>` | `mr.code_visit` | medical_records (view; POST edit) | Coded abstract (principal + secondary ICD-10 checked, procedures, note; refused with an open query), query to the doctor, close an answered query. (MR) |
| GET, POST | `/records/roi` | `mr.roi` | medical_records (view; POST create) | Release-of-information requests (open / closed, overdue) and a new request (requester, purpose, items, authorisation / order reference; due in 30 days). (MR) |
| GET, POST | `/records/roi/<int:rid>` | `mr.roi_view` | medical_records (view; POST create / approve / release) | Request: authorisation reference, approve (third party needs the authorisation; deceased → next of kin) / reject with a reason, record the release (delivery, pages). (MR) |
| GET, POST | `/emr/my-records/` | `mrdoc.mine` | emr_patients (view; POST consult) | The signed-in doctor's incomplete records and the coders' queries to answer. (MR) |
| GET, POST | `/emr/rehab/encounter/<int:eid>` | `rehabdoc.refer` | emr_patients (view; POST consult) | Refer to physiotherapy / occupational / speech therapy with service lines (units per session × sessions = order qty); insured OP visits wait for the insurer's approval; IP posted to the account. (RH) |
| GET | `/rehab/` | `rehab.index` | rehab (view) | Referrals by discipline (open / closed) with sessions billed / done / pending. (RH) |
| GET | `/rehab/<int:rid>` | `rehab.view` | rehab (view) | Referral: lines with ordered / billed / done / pending / not billed and the insurer's approval, assessments, goals, appointments, session notes, discharge. (RH) |
| POST | `/rehab/<int:rid>/accept` | `rehab.accept` | rehab (edit) | Accept with a therapist, or decline with a reason. (RH) |
| POST | `/rehab/<int:rid>/assessment` | `rehab.assessment` | rehab (create) | Initial / discharge assessment: pain, Barthel Index (all ten items or none, total computed), FOIS, findings, plan. (RH) |
| POST | `/rehab/<int:rid>/goal` | `rehab.goal` | rehab (create) | Add a goal (target date) or set its status. (RH) |
| POST | `/rehab/<int:rid>/session` | `rehab.session` | rehab (create) | Record a session (lines delivered – each needs a billed session left –, minutes, pain before / after) or did not attend; closes the linked appointment. (RH) |
| POST | `/rehab/<int:rid>/discharge` | `rehab.discharge` | rehab (edit) | Discharge from therapy (summary, home programme; needs the discharge assessment); future appointments cancelled. (RH) |
| GET | `/rehab/<int:rid>/print` | `rehab.print_summary` | rehab (print) | Rehabilitation summary (audited). (RH) |
| POST | `/rehab/<int:rid>/book` | `rehab.book` | rehab (create) | Book one appointment or a series (every N days) against a service line and / or a room with a therapist; refused when the room is full, the therapist busy or more than the sessions left to book. (RH) |
| POST | `/rehab/appointment/<int:aid>` | `rehab.appointment` | rehab (create) | Appointment Arrived / Did not attend / Cancelled. (RH) |
| GET | `/rehab/board` | `rehab.board` | rehab (view) | Day board of appointments per room. (RH) |
| GET, POST | `/rehab/rooms` | `rehab.rooms` | rehab (view; POST edit) | Therapy rooms (discipline, capacity): add, activate / deactivate. (RH) |
| GET, POST | `/rehab/approvals` | `rehab.approvals` | billing or ins_preauth (create; shared) | Insured OP therapy lines awaiting the insurer: record approved sessions, the payer's approved amount and approval number; approved sessions billed to the insurer at that amount, the rest to the patient (cash) or dropped. (RH) |
| GET | `/radiology/` | `radiology.worklist` | rad_worklist | Worklist |
| GET | `/radiology/authorise` | `radiology.authorise` | rad_authorise | Authorise |
| GET,POST | `/radiology/authorise/<int:rid>` | `radiology.authorise_result` | rad_authorise | Authorise result |
| POST | `/radiology/order/<int:oid>/<step>` | `radiology.step` | rad_worklist | Step |
| GET,POST | `/radiology/report/<int:oid>` | `radiology.report` | rad_worklist | Report |
| GET | `/radiology/report/<int:oid>/print` | `radiology.print_report` | rad_worklist | Print report |

#### User Management

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/users/` | `users.index` | users | Index |
| GET,POST | `/users/<int:uid>/edit` | `users.edit` | users | Edit |
| POST | `/users/<int:uid>/two-step/reset` | `users.mfa_reset` | users | Reset a user's two-step sign-in (edit): clears the key, ends their sessions |
| GET | `/admin/audit/` | `audittrail.index` | audit_trail | Audit trail, newest 300: filters user_id, action, entity, entity_id, from, to; `verify=1` checks the hash chain (audited `verify_audit`); security settings |
| POST | `/admin/audit/settings` | `audittrail.save_settings` | audit_trail | idle_minutes (5–240), mfa_policy Off / Administrators / Everyone (edit) |
| GET,POST | `/users/new` | `users.create` | users | Create |

#### Shared and cross-module

| Method | Path | Endpoint | Menu (view needed) | Purpose |
|---|---|---|---|---|
| GET | `/` | `dashboard.index` | any signed-in user | Home: tiles for the modules this user may open. |
| GET,POST | `/account` | `auth.account` | any signed-in user | Account |
| POST | `/critical/<int:aid>/escalate` | `critical.escalate` | checked in the view (by context) | A supervisor records whom an overdue critical result was escalated to (on-call doctor, head of department). |
| GET | `/diagnostics/file/<int:fid>` | `diag.file` | checked in the view (by context) | An image or report file of a result (staff of the section; doctors once authorised). |
| GET | `/inventory/api/items` | `invapi.items` | checked in the view (by context) | Items |
| GET,POST | `/login` | `auth.login` | public | Login |
| GET,POST | `/blood-bank/eq/<token>` | `bbeq.fill` | public (token-gated) | Donor self-service e-Questionnaire via single-use 24h token link (no donor PII shown; validates Yes/No & Choice answers; marks token used on submit). |
| POST | `/logout` | `auth.logout` | any signed-in user | Logout (audited) |
| GET,POST | `/login/verify` | `auth.mfa` | public (a pending sign-in) | Second sign-in step: `code` (6-digit TOTP), or enrolment when the policy requires it; expires 5 minutes after the password; wrong codes count towards the lockout |
| POST | `/language` | `i18n.set_language` | public | Interface language: `language` (`en` / `ar`), `next` (safe path). Signed in: saved as `users.language` (audited `set_language`); before sign-in: this browser's session, kept as the user's language at sign-in |
| GET,POST | `/account/two-step` | `auth.mfa_setup` | any signed-in user | Turn on / replace two-step sign-in: shows the setup key, `code` confirms |
| POST | `/account/two-step/off` | `auth.mfa_disable` | any signed-in user | Turn it off (`current_password`; refused when the policy requires it) |
| GET | `/keepalive` | `auth.keepalive` | any signed-in user | 204; keeps the session from timing out while the user types (`common.js`) |
| GET | `/tab-check` | `auth.tab_check` | any signed-in user (X-CSRF-Token, X-Tab-Token headers) | `{"ok": true}` when the tab key is one of this sign-in's tab keys (`static/tab_guard.js`; per-tab sign-in) |
| GET,POST | `/quality/incidents/report` | `incidents.report` | any signed-in user | Report an incident / near miss / unsafe condition: kind, category, occurred_at, department_id, location, mrn, harm, description, immediate_action, people_involved, anonymous (no reporter, audit row without user / address). |
| GET | `/quality/incidents/mine` | `incidents.mine` | any signed-in user | The user's named reports with status and closure summary. |
| POST | `/quality/infection/patient/<int:pid>/isolate` | `infection.isolate` | checked in the view (by context) | Start isolation precautions from the chart: kind (Contact / Droplet / Airborne / Contact + Droplet / Protective), reason; `infection.may_isolate()` (infection_control isolate, EMR consult or Vitals create). |
| POST | `/quality/infection/isolation/<int:iid>/end` | `infection.end_isolation` | checked in the view (by context) | End an isolation with end_reason (same check). |
| GET | `/notes/<int:nid>` | `notes.view` | checked in the view (by context) | View |
| POST | `/notes/<int:nid>/delete` | `notes.delete` | checked in the view (by context) | Delete |
| GET,POST | `/notes/<int:nid>/edit` | `notes.correct` | checked in the view (by context) | Correct |
| POST | `/notes/<int:nid>/verify` | `notes.verify` | checked in the view (by context) | Verify |
| GET,POST | `/notes/encounter/<int:eid>` | `notes.fill` | checked in the view (by context) | Write a new note on the encounter (kind=emr or nursing picks the templates offered). |
