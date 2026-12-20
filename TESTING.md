# Ḥayāh – test strategy

How the system is tested, what each layer protects, and what to add with each feature.
Run everything with `.venv/Scripts/python -m pytest -q` (312 tests, about 21 minutes; keep it passing). Since 20 Dec
(user: "Use the faster option from next part") each part runs the changed module's tests plus the app-wide checks
(`-k "<module words> or i18n or arabic or every_route or route_catalogue or menu_action or inline_code or json_helpers or merge or privilege"`, about 3–4 minutes) before its push, and the full suite runs once before a group of parts is pushed or once a
day – the app-wide checks are in the subset because a module-only subset once missed a failure in another module.

## 1. Layers

| Layer | Where | What it proves |
|---|---|---|
| Unit | small functions in `tests/test_app.py` (`safe_path`, `finite_float`, `password_problem`, `ipd.census`, `ews`, `ot_tariff`, `einvoice`, `blood_bank.evaluate_exam` / `_valid_answer` / `iso7064_check`) | rules with many edge cases, without HTTP |
| Route / integration | Flask test client against a temporary SQLite file (`app` / `client` fixtures) | a page or action end to end: privileges, CSRF, validation, database effect, audit |
| Workflow | one test walks a whole process (purchase PR → payment, lab sample → authorised result, admission → discharge) | steps hand over correctly and status rules hold |
| Invariants | helpers such as `assert_bill_invariants(app)` called after a workflow | money and stock always add up, whatever path got there |
| Concurrency | threads with separate test clients on the same database file | POST requests take the write lock (`BEGIN IMMEDIATE`) so read-then-write steps can't interleave |
| Upgrade | build an old-shape database, call `migrate()` | existing installations upgrade without data loss (`had_<table>` grants, `EXTRA_COLUMNS`) |
| Operations | CLI runner (`init-db`, `backup-db`, `dr-*`, `worker --once`) | backup is complete and restorable; recovery bundles are verified (hashes, audit chain, pinned key) and tampering is refused; jobs run once with a lease; no secrets written to disk |
| Language | `test_i18n_catalogue_covers_templates_menus_and_helpers`, `test_every_page_renders_in_arabic`, per-slice `…_pages_in_arabic` tests, `test_setup_screens_in_arabic_and_no_page_submits_arabic_values` | every shown text has Arabic; every page renders right-to-left; no dropdown submits an Arabic value; patient prints stay bilingual; Arabic digits are saved as 0-9 |
| External stubs | `S3Stub` (checks SigV4, MD5, SHA-256), `MLLPStub` (HL7 ACK / NAK) | off-site uploads and HL7 sending without network access |
| Manual UI | throwaway instance (`init_db` + `seed_demo` on a temporary database) in the browser | layout, scripts, print pages; never the dev database |

## 2. Critical paths (must always have a test)

1. **Access control** – every route needs sign-in (`test_every_route_needs_sign_in`); each menu's view privilege;
   write actions need their action privilege; a user manager can't grant or take over more than they hold.
2. **Authentication** – lockout per username and per address (also behind a proxy), password rules, a password
   change ends other sessions, redirects after sign-in stay on this site; two-step sign-in (RFC vectors, replay,
   expiry, policy, admin reset), idle timeout; the audit chain detects a changed and a removed row.
3. **Patient identity** – MRN unique, duplicate check, soft delete and restore.
4. **Money** – bill totals = items, paid = payments, never paid above net; discounts, refunds, cancellation;
   IP running account and final bill; simultaneous payments can't overpay.
5. **Medication safety** – allergy and interaction checks on prescribing and dispensing, override reasons kept.
6. **Stock** – first-expiry-first issue, no negative stock, cancelled invoice returns stock, GRN approval posts once.
7. **Results** – lab / imaging results reach the chart only after authorisation; critical values raise alerts.
8. **Data safety** – backup integrity, migrations on an old database, recovery bundles (tampering, stale or suspect
   bundles refused), off-site copies with retry.
9. **Language** – data stays English whatever the user's language; Arabic catalogue complete.
10. **Blood bank donor safety** – public e-Questionnaire token isolation (404 on invalid/used/expired tokens, no donor PII exposed), strict `Yes/No` and `Choice` validation on main and sub-questions (both public and manual forms), refusal to pass or downgrade a `Permanent` deferral flag to `Temporary`, and physical-exam auto-deferral thresholds; collection (58b-1) only after today's Fit exam, one bag out of the Blood Bank store (refused when none), DIN check character against the published ISBT 128 example, unit in quarantine, the 56-day interval started even after a failed collection; processing (58b-2): separation limits, reactive results held until *Block the donor* (units discarded, donor blocked) or *Repeat the test*, release only by someone who entered no result, two-person manual release never with a reactive result, expired units only discarded; Laboratory Donor Tests (58b-3): receive before entry, a different user authorises or returns, only authorised results count, separation refused after the product's time limit; blood requests (58c-1): exhaustive compatibility matrix, wrong-blood-in-tube refusal, two-sample rule, a unit reserved once, IAT with a positive screen, incompatible and expired-sample reservations freed, Laboratory cross-match authorised by a second user; issue / transfusion (58c-2): charging and reversal on return, wrong patient / unit blocked and logged at the bedside, vitals and completion, reaction → incident and investigation, late return discarded, emergency issue group rules, recall of an issued unit. CSSD (59a): wash / pack / load / release cycle with the CSSD sub-store stock taken, implant quarantine and two-person release, positive BI recall, expiry, issue to a location and for a surgery with patient traceability confirmed on the OT case (`test_cssd_59a_*`); 59b-1 versions, receipts, inspection discrepancy → incomplete label, packing checklist, issue for an OP procedure order (`test_cssd_59b1_*`); 59b-2 Bowie-Dick gate, QC log, repairs (`test_cssd_59b2_*`; helper `cssd_bowie_dick`); 59c-1 storage bins, put-away / move, reservations for a scheduled surgery (expiry at the surgery's start, refusal for another use, lapse on postponement, preselected on issue; `test_cssd_59c1_*`, helper `cssd_sterile_pack`); 59c-2 department requests: reject needs a reason, allocation first expiry first skipping reserved packs, only requested sets up to their quantity, acknowledgement once per pack → Received, cancel only before issue, unused intact pack back to the store (`test_cssd_59c2_*`); 59c-3 loaner sets (second-person count on receipt, offered for its surgery, returned only after washing, shortfall note, retired) and the implant register (GS1 UDI parsed incl. serial, lot or serial required, expired refused, found by lot, removal kept with a reason) and the device SFDA (MDNR) field not checked against the drug list (`test_cssd_59c3_*`); 59d-1 non-conformance → incident, positive BI recall with notices (surgeon, infection control), the sterilizer's loads since its last negative BI, closure only with notices recorded, packs back, a note and a licence when required, recall by hand (`test_cssd_59d1_*`, helper `cssd_load_row`); 59d-2 dashboard counts, period report with BI / Bowie-Dick rates and CSV, par levels with held / on order / short and the shortfall request (`test_cssd_59d2_*`). M2 maternity: derived + recorded risk, test schedule, ordering on the open visit, overdue visits, the EMR-consult guard (`test_m2_risk_assessment_investigations_and_overdue_visits`). M3-1 labour: start / duplicate refused, observation checks (order, future, ranges), Labour Care Guide progress / second-stage / vital-sign alerts, Arabic alert, end as transferred (`test_m3_labour_partograph_alerts_and_end`). M3-2: twin delivery checks, pregnancy closed, live birth registered (stillbirth not), flags, neonatal death early / late, prints (`test_m3_delivery_babies_registration_and_neonatal_death`). M3-3: structured early-loss close, MTP gestation / indication rules, committee (3+ members, not the requester), consents, perform closes the pregnancy, report (`test_m3_early_pregnancy_loss_and_mtp_committee_rules`). M4 postnatal: WHO contacts done / missed, mother and baby danger signs, screening and vaccines, no checks for a stillbirth, print (`test_m4_postnatal_contacts_visits_and_newborn_checks`). N1 NICU: episode needs the ADT admission, duplicate refused, flowsheet checks and neonatal alerts (ROP oxygen rule), end with a note (`test_nicu_episode_on_adt_admission_flowsheet_alerts`). N2: corrected age, regained birth weight, screening due dates (29-week baby vs term), results, discharge summary (`test_nicu_growth_screening_due_and_discharge_summary`). Rooming-in: cradle for the live birth only, no admission / bill / extra occupied bed, bed board and nursing list line, band with the mother's MRN, ADT admission of the baby and the mother's discharge end it (`test_rooming_in_cradle_and_newborn_band`). Front-office outpatient flow (16 Dec): doctor-completed queue and conditional after-visit actions, prints, follow-up saved and booked with its date, nurse token call / allergy / intake, pharmacy prescription print, digits-only mobile (`test_front_office_doctor_completed_queue_and_prints`, `test_doctor_follow_up_recommendation_*`, `test_nurse_token_call_*`, `test_pharmacy_prescription_print_*`, `test_mobile_number_input_*`). Form validation messages in Arabic (`test_form_validation_messages_show_in_arabic`; the catalogue test also covers validation lists, problem-check helpers and screen constants). A whole-app Arabic sweep (every GET page as an Arabic user, English phrases listed) was run on 16 Dec: what remains in English is data (master records, dropdown values, seeded texts) and the IT pages. Obstetrics M1 (17 Dec): `test_anc_pregnancy_and_visits_workflow` (create → derived EDD / gestational age → one Active episode → visit → edit → audited print → close → refusal after close → new episode), `test_anc_access_and_form_validation` (anonymous → login, no privilege → 403, view-only write → 403, invalid input re-rendered), `test_anc_schema_and_privilege_migration` (old-shape tables restored and `emr_patients` consult holders granted the four `anc` actions, idempotent); `flask --app hms i18n-missing` prints nothing.

## 3. Rules for new tests

- Use the helpers (`login`, `token`, `make_user`, `check_in`, `bill_of` …) instead of raw SQL setup where a page exists.
- Assert the database effect, not only the flash message; call the invariant helpers after money or stock changes.
- A security fix comes with a test that fails without it (try the attack, expect refusal).
- A concurrency test must fail without the fix at least sometimes; run it a few times with the fix removed.
- Test passwords: at least 10 characters and not containing the username.
- Tests compare English text: when wrapping a template in `tr()`, keep the English output identical. A new page
  module gets an Arabic check with `arabic_pages_keep_english_values(app, client, blueprints, minimum)`.
- Tests that set a user's language to `ar` set it back to `en` at the end (other assertions in the same test expect
  English).

## 4. Known gaps

- No browser (end-to-end JavaScript) tests: the page scripts (`static/*.js`: allergy pop-ups, order basket, line editors) are
  checked by hand on a throwaway instance. Tests do check that no template or script carries inline code (the
  CSP would block it) and that every page without URL parameters renders.
- No load test; SQLite with one writer is expected to serve a single hospital site.
- Print layouts (wristband, admission slip, prescriptions) are checked for content, not appearance.
- The Arabic wording is checked for presence, not quality: it is a draft for the hospital to review (report pages use
  fragment translations around figures).
- Live endpoints (S3 provider, Mirth, CHI) are not exercised; the stubs stand in for them.
