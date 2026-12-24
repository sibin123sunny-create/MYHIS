# PostgreSQL test servers on this PC

There are two. The tests use the **second one (port 5433)**: it sorts text as the HIS does and needs no administrator password.

    .venv\Scripts\python postgresql-test\scripts\local_server.py start      (also: stop, status)

It lives in `.pytest_cache\pg`, only this computer can reach it, and it doesn't start with Windows: run *start* after the PC was
restarted. If its folder is deleted, *start* makes it again. Its random passwords are only in `%APPDATA%\postgresql\pgpass.conf`.

The rest of this page describes the first server (port 5432), which was installed by hand.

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

**Don't set `HMS_DATABASE_URL` for the real HIS:** until part 57d-6 it accepts only a database whose name ends in `_test`.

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

## Sorting rules (57d-2)

The HIS needs a database with the built-in locale `C.UTF-8`, so that text sorts as today. To make the test database again with it (it holds no
data worth keeping; asks for the `postgres` password):

    powershell -NoProfile -ExecutionPolicy Bypass -File "D:\My HIS\postgresql-test\scripts\test_database.ps1"

## Run the HIS tests on PostgreSQL (57d-1b, about 18 minutes)

    $env:HMS_TEST_DATABASE_URL = "postgresql://hms_test_user@localhost:5433/hms_test"
    .venv\Scripts\python -m pytest -q --postgres

## Repeat the check (from `D:\My HIS`)

The check is now part of the test suite. For the whole application (about 75 minutes):

    $env:HMS_TEST_DATABASE_URL = "postgresql://hms_test_user@localhost:5433/hms_test"
    .venv\Scripts\python -m pytest -q --sql-translated --sql-report

The result is in `.pytest_cache\sql_report.txt`. The older scripts below read the statements recorded **before** the corrections:

    .venv\Scripts\python postgresql-test\scripts\schema.py
    .venv\Scripts\python postgresql-test\scripts\pgcheck.py

`schema.py` makes a throwaway SQLite database for the table structure; `pgcheck.py` has PostgreSQL read the statements in `all.json` against
empty tables, which it removes afterwards. `run.py postgresql-test\scripts\all.json` lists the grouping and blank-value problems.
`all.json` holds statement texts only, never patient or other values.
