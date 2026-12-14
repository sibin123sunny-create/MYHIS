# Ḥayāh – test strategy

How the system is tested, what each layer protects, and what to add with each feature.
Run everything with `.venv/Scripts/python -m pytest -q` (about 3 minutes; keep it passing).

## 1. Layers

| Layer | Where | What it proves |
|---|---|---|
| Unit | small functions in `tests/test_app.py` (`safe_path`, `finite_float`, `password_problem`, `ipd.census`) | rules with many edge cases, without HTTP |
| Route / integration | Flask test client against a temporary SQLite file (`app` / `client` fixtures) | a page or action end to end: privileges, CSRF, validation, database effect, audit |
| Workflow | one test walks a whole process (purchase PR → payment, lab sample → authorised result, admission → discharge) | steps hand over correctly and status rules hold |
| Invariants | helpers such as `assert_bill_invariants(app)` called after a workflow | money and stock always add up, whatever path got there |
| Concurrency | threads with separate test clients on the same database file | POST requests take the write lock (`BEGIN IMMEDIATE`) so read-then-write steps can't interleave |
| Upgrade | build an old-shape database, call `migrate()` | existing installations upgrade without data loss (`had_<table>` grants, `EXTRA_COLUMNS`) |
| Operations | CLI runner (`init-db`, `backup-db`) | backup is complete and restorable; no secrets written to disk |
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
8. **Data safety** – backup integrity, migrations on an old database.

## 3. Rules for new tests

- Use the helpers (`login`, `token`, `make_user`, `check_in`, `bill_of` …) instead of raw SQL setup where a page exists.
- Assert the database effect, not only the flash message; call the invariant helpers after money or stock changes.
- A security fix comes with a test that fails without it (try the attack, expect refusal).
- A concurrency test must fail without the fix at least sometimes; run it a few times with the fix removed.
- Test passwords: at least 10 characters and not containing the username.

## 4. Known gaps

- No browser (end-to-end JavaScript) tests: the page scripts (`static/*.js`: allergy pop-ups, order basket, line editors) are
  checked by hand on a throwaway instance. Tests do check that no template or script carries inline code (the
  CSP would block it) and that every page without URL parameters renders.
- No load test; SQLite with one writer is expected to serve a single hospital site.
- Print layouts (wristband, admission slip, prescriptions) are checked for content, not appearance.
