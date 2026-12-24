# PostgreSQL test server on this PC

For development and testing only, with made-up data. The HIS itself still runs on SQLite. No passwords are stored in this folder.

| Item | Value |
|---|---|
| Version | PostgreSQL 19.0 (EnterpriseDB installer, signature checked) |
| Program / data folder | `D:\PostgreSQL\19` / `D:\PostgreSQL\19\data` |
| Windows service | `postgresql-x64-19` (starts with Windows) |
| Address | `localhost`, port 5432; other computers can't reach it |
| Test database / user | `hms_test` / `hms_test_user` (no administrator rights) |
| Test user's password | only in `%APPDATA%\postgresql\pgpass.conf` (random, made by the setup script) |
| `postgres` administrator password | known only to you; not stored |
| Extension | `citext` 1.8 in `hms_test` |
| Python library | `psycopg` 3.3.11 in `.venv` (not yet in `requirements.txt`) |
| Installer SHA-256 | `2295D28CB6821E830DFD9593624E15DC178B3CE81A79FDC1E1DAEE5956F536EE` |

**Don't set `HMS_DATABASE_URL`:** the HIS refuses to start with it until part 57d-1b is built.

## Everyday commands (PowerShell)

Open the test database (no password asked):

    & "D:\PostgreSQL\19\bin\psql.exe" -h localhost -U hms_test_user hms_test

Stop or start the server (PowerShell opened as administrator):

    Stop-Service postgresql-x64-19
    Start-Service postgresql-x64-19

New password for the test user, or the database is missing: run `scripts\setup_pg.ps1` again (it asks for the `postgres` password and
also makes you choose a new one).

## Results of 24 Dec 2026

- `refused-by-postgresql.csv` – the 30 statements PostgreSQL refuses, and 5 that are not faults.
- `blank-value-order.csv` – the 122 statements that would sort blank values differently (124 rows: two are used in two places).
- Explanation and planned fixes: `IMPLEMENTATION_PLAN.md`, end of *Phase 57d-3*. History: `handoff.md` section 102.

All 30 were corrected and the order of blank values kept the same day (57d-3e, `handoff.md` section 103); the two lists show the state before.

## Repeat the check (from `D:\My HIS`)

The check is now part of the test suite. For the whole application (about 75 minutes):

    $env:HMS_TEST_DATABASE_URL = "postgresql://hms_test_user@localhost:5432/hms_test"
    .venv\Scripts\python -m pytest -q --sql-translated --sql-report

The result is in `.pytest_cache\sql_report.txt`. The older scripts below read the statements recorded **before** the corrections:

    .venv\Scripts\python postgresql-test\scripts\schema.py
    .venv\Scripts\python postgresql-test\scripts\pgcheck.py

`schema.py` makes a throwaway SQLite database for the table structure; `pgcheck.py` has PostgreSQL read the statements in `all.json` against
empty tables, which it removes afterwards. `run.py postgresql-test\scripts\all.json` lists the grouping and blank-value problems.
`all.json` holds statement texts only, never patient or other values.
