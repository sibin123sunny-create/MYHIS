"""Copy a hospital's data from SQLite to an empty PostgreSQL database, once (phase 57d-5; rules in IMPLEMENTATION_PLAN.md).

`flask --app hms pg-copy --check` only looks; `pg-copy` copies. The SQLite file is only read. Everything goes into one transaction: the
new database holds all of it, compared value by value, or nothing. Texts shown or stored name tables, columns and row ids, never values."""
import hashlib
import json
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path

from .. import dbapi
from . import _present, load, upgrade

BATCH = 5000
# What people check first; the comparison of every value is what proves the copy
TOTALS = {"Patients": "SELECT COUNT(*) FROM patients", "Bills (net)": "SELECT COALESCE(SUM(net), 0) FROM bills",
          "Payments": "SELECT COALESCE(SUM(amount), 0) FROM payments",
          "Stock (at cost)": "SELECT COALESCE(SUM(qty * cost_rate), 0) FROM stock_batches",
          "Ledger (debit)": "SELECT COALESCE(SUM(debit), 0) FROM gl_lines", "Ledger (credit)": "SELECT COALESCE(SUM(credit), 0) FROM gl_lines"}


def stored(t):
    """The columns that hold data (a computed one is made again by the database)."""
    return [n for n, c in t["columns"].items() if not c.get("generated")]


def problems(src, schema):
    """Why this file can't be copied as it is: one line each, empty when it can. Reads only."""
    out, tables = [], set(dbapi.table_names(src))
    for t in sorted(x for x in tables - set(schema["tables"]) if not x.startswith("sqlite_")):
        out.append(f"{t}: this table is unknown to this version of the HIS")
    for t in sorted(set(schema["tables"]) - tables):
        out.append(f"{t}: the table is missing (start this version of the HIS once on the SQLite file, then copy)")
    for name, t in schema["tables"].items():
        if name not in tables:
            continue
        have, want = set(dbapi.columns(src, name)), set(t["columns"])
        unknown, missing = have - want, set(stored(t)) - have
        if unknown or missing:
            out.append(f"{name}: columns differ (unknown: {', '.join(sorted(unknown)) or '-'}; missing: {', '.join(sorted(missing)) or '-'})")
            continue
        row = "id" if "id" in want else "rowid"
        if "facility_id" in want:  # nobody would ever see such a row again
            lost = src.execute(f'SELECT COUNT(*) FROM "{name}" WHERE facility_id NOT IN (SELECT id FROM facilities)').fetchone()[0] if "facilities" in tables else 0
            if lost:
                out.append(f"{name}: {lost} rows belong to a facility that doesn't exist")
        for n in stored(t):
            kind = t["columns"][n]["type"]
            bad = {"bigint": f"typeof(\"{n}\") NOT IN ('integer', 'null')", "double precision": f"typeof(\"{n}\") NOT IN ('real', 'integer', 'null')"}.get(
                kind, f"typeof(\"{n}\") NOT IN ('text', 'null') OR instr(\"{n}\", char(0)) > 0")
            found = [r[0] for r in src.execute(f'SELECT "{row}" FROM "{name}" WHERE {bad} LIMIT 4')]
            if found:
                out.append(f"{name}.{n}: not a valid {'text' if kind in ('text', 'citext') else 'number'} ({row} {', '.join(map(str, found[:3]))}{' …' if len(found) > 3 else ''})")
            if kind == "citext":  # É and é are one letter there, and one name can't be there twice
                seen, twice = {}, []
                single = any(c == f"UNIQUE ({n})" for c in t["constraints"].values())
                for rid, v in src.execute(f'SELECT "{row}", "{n}" FROM "{name}" WHERE "{n}" IS NOT NULL') if single else ():
                    if isinstance(v, str) and seen.setdefault(v.lower(), rid) != rid:
                        twice.append(f"{seen[v.lower()]} and {rid}")
                if twice:
                    out.append(f"{name}.{n}: the same name twice when capitals don't count ({row} {'; '.join(twice[:3])})")
    out += [f"{t}: row {rid} refers to a row of {parent} that doesn't exist" for t, rid, parent in dbapi.broken_references(src)[:20]]
    return out


def _clean(kinds, row):
    """A row in one form for both databases: whole amounts are 200.0 in one and 200 in the other."""
    return tuple(float(v) if k == "double precision" and v is not None else v for k, v in zip(kinds, row))


class Sum:
    """Rows and a checksum over every value, whatever the order of the rows."""
    def __init__(self):
        self.rows, self.total = 0, 0

    def add(self, row):
        self.rows += 1
        self.total = (self.total + int.from_bytes(hashlib.sha256(repr(row).encode("utf-8", "surrogatepass")).digest(), "big")) % (1 << 256)

    def text(self):
        return f"{self.total:064x}"


def copy(src, target, audit_key, say=lambda text: None):
    """Fill the empty `target` (a connection of the adapter) from `src`, both open. Returns the report. Commits only when all is equal."""
    from ..security import verify, write_chain
    raw, schema = target.raw, load()
    if _present(raw)[0]:
        raise RuntimeError("The PostgreSQL database is not empty. Nothing was changed: use a new, empty database.")
    chain = verify(src, audit_key)
    report = {"tables": {}, "totals": {}, "audit": {k: chain[k] for k in ("ok", "rows", "broken_id", "reason", "last_hash")}}
    with raw.transaction():
        # keys and checks first, so that every row is checked as it comes; references and lists' indexes when all is there
        bare = {"tables": {n: {**t, "constraints": {k: v for k, v in t["constraints"].items() if not k.startswith("fk_")}}
                           for n, t in schema["tables"].items()},
                "indexes": {n: sql for n, sql in schema["indexes"].items() if sql.startswith("CREATE UNIQUE")}, "open": True}
        upgrade(raw, schema=bare)
        own_steps = [r[0] for r in raw.execute("SELECT step FROM upgrade_steps")]
        raw.execute("DELETE FROM upgrade_steps")
        kept = dict(src.execute("SELECT name, seq FROM sqlite_sequence").fetchall()) if dbapi.table_exists(src, "sqlite_sequence") else {}
        for name, t in schema["tables"].items():
            cols = stored(t)
            kinds, names = [t["columns"][n]["type"] for n in cols], ", ".join(f'"{n}"' for n in cols)
            there, here = Sum(), Sum()
            with raw.cursor() as cur, cur.copy(f'COPY "{name}" ({names}) FROM STDIN') as out:
                rows = src.execute(f'SELECT {names} FROM "{name}"')
                while batch := rows.fetchmany(BATCH):
                    for row in batch:
                        row = _clean(kinds, row)
                        there.add(row)
                        out.write_row([v if v is None or isinstance(v, str) else repr(v) for v in row])
            raw.execute(f'DECLARE hms_compare NO SCROLL CURSOR FOR SELECT {names} FROM "{name}"')  # in parts: a year is millions of rows
            while batch := raw.execute(f"FETCH {BATCH} FROM hms_compare").fetchall():
                for row in batch:
                    here.add(_clean(kinds, row))
            raw.execute("CLOSE hms_compare")
            if (there.rows, there.total) != (here.rows, here.total):
                raise RuntimeError(f"{name}: the copy differs from the original ({there.rows} rows, {here.rows} copied). Nothing was kept.")
            report["tables"][name] = {"rows": there.rows, "checksum": there.text()}
            if t["columns"].get("id", {}).get("identity"):  # a deleted row's number is not given again either
                top = max(kept.get(name) or 0, raw.execute(f'SELECT COALESCE(MAX(id), 0) FROM "{name}"').fetchone()[0])
                if top:
                    raw.execute("SELECT setval(pg_get_serial_sequence(%s, 'id'), %s)", (f'"{name}"', top))
            if there.rows > 10000:
                say(f"{name}: {there.rows} rows")
        for step in own_steps:
            raw.execute("INSERT INTO upgrade_steps (step) VALUES (%s) ON CONFLICT DO NOTHING", (step,))
        say("Checking references and building the indexes …")
        upgrade(raw)
        ids = [r[0] for r in raw.execute("SELECT id FROM facilities ORDER BY id")]  # from here on the facility filter is on (E2-1)
        raw.execute("SELECT set_config('hms.facilities', %s, true)", ("{" + ",".join(map(str, ids)) + "}",))
        for label, sql in TOTALS.items():
            a, b = src.execute(sql).fetchone()[0], target.execute(sql).fetchone()[0]
            if abs(a - b) > 0.005:
                raise RuntimeError(f"{label}: the totals differ. Nothing was kept.")
            report["totals"][label] = round(a, 2)
        again = verify(target, audit_key)
        if {k: again[k] for k in report["audit"]} != report["audit"]:
            raise RuntimeError("The audit trail of the copy differs from the original. Nothing was kept.")
        if chain["ok"]:
            write_chain(target, [(audit_key, None, "pg_copy", "database", None, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), None,
                                  f"copied from SQLite: {sum(x['rows'] for x in report['tables'].values())} rows, last audit hash {chain['last_hash'][:16]}")])
    raw.execute("ANALYZE")
    return report


def run(source, url, audit_key, only_check=False, report_dir=None, say=lambda text: None):
    """The whole job from a consistent snapshot of the live SQLite file. Returns (problems, report)."""
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="hms-copy-", dir=report_dir, ignore_cleanup_errors=True) as tmp:  # patient data: gone afterwards
        snap = Path(tmp) / "snapshot.sqlite"
        live, dst = dbapi.open_file(source, timeout=dbapi.BUSY_SECONDS), dbapi.open_file(snap)
        live.backup(dst)
        live.row_factory = dst.row_factory = dbapi.Row
        mark = "SELECT COALESCE(MAX(id), 0) FROM audit_log"
        try:
            damage = dbapi.integrity_problem(dst)
            found = [f"The SQLite file is damaged: {damage}"] if damage else problems(dst, load())
            if found or only_check:
                return found, None
            from . import connection  # needs psycopg; the command's name must exist without it
            target = connection.connect(url)
            try:
                report = copy(dst, target, audit_key, say)
            finally:
                target.close()
            report["used_meanwhile"] = live.execute(mark).fetchone()[0] != dst.execute(mark).fetchone()[0]
        finally:
            dst.close()
            live.close()
    report["seconds"] = round(time.time() - started)
    if report_dir:
        path = Path(report_dir) / f"pg-copy-{datetime.now():%Y%m%d-%H%M%S}.json"
        path.write_text(json.dumps(report, indent=1), encoding="utf-8")
        report["file"] = str(path)
    return [], report


def export(url, target_file):
    """The PostgreSQL data as one SQLite file, from one moment, while the HIS is used (57d-6). Every value is read back and compared.
    `pg-copy` puts such a file into an empty database again. Returns {table: rows}."""
    from flask import current_app, g
    from ..db import migrate
    from . import connection
    with current_app.app_context():  # its own `g`: an empty file with this version's tables, made by the usual upgrade
        g.db = dst = dbapi.connect(target_file)
        migrate()
        dst.commit()
        dbapi.check_references(dst, False)
        triggers = dbapi.triggers(dst)
        src, schema = connection.connect(url), load()["tables"]
        try:
            from ..sites import whole_group
            whole_group(src)  # every facility, also closed ones: without this the backup would be empty and look complete (E2-1 rule 6)
            raw = src.raw
            raw.execute("BEGIN ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            if raw.execute("SELECT COUNT(*) FROM facilities").fetchone()[0] > 1:
                dbapi.keys_per_facility(dst)
            unknown = set(_present(raw)[0]) - set(schema)
            if unknown:
                raise RuntimeError(f"Tables this version of the HIS doesn't know would be missing in the backup: {', '.join(sorted(unknown))}")
            dst.begin_write()
            for name, _sql in triggers:
                dst.execute(f'DROP TRIGGER "{name}"')
            dst.execute("DELETE FROM sqlite_sequence")
            counts = {}
            for name, t in schema.items():
                cols = stored(t)
                kinds, names = [t["columns"][n]["type"] for n in cols], ", ".join(f'"{n}"' for n in cols)
                there, here = Sum(), Sum()
                dst.execute(f'DELETE FROM "{name}"')
                raw.execute(f'DECLARE hms_export NO SCROLL CURSOR FOR SELECT {names} FROM "{name}"')
                put = f'INSERT INTO "{name}" ({names}) VALUES ({", ".join("?" * len(cols))})'
                while batch := raw.execute(f"FETCH {BATCH} FROM hms_export").fetchall():
                    rows = [_clean(kinds, r) for r in batch]
                    for r in rows:
                        there.add(r)
                    dst.executemany(put, rows)
                raw.execute("CLOSE hms_export")
                for r in dst.execute(f'SELECT {names} FROM "{name}"'):
                    here.add(_clean(kinds, r))
                if (there.rows, there.total) != (here.rows, here.total):
                    raise RuntimeError(f"{name}: the backup differs from the database. Nothing was saved.")
                counts[name] = there.rows
                if t["columns"].get("id", {}).get("identity"):  # numbers of deleted rows aren't given again after a restore
                    last, used = raw.execute(f"SELECT last_value, is_called FROM {raw.execute('SELECT pg_get_serial_sequence(%s, %s)', (chr(34) + name + chr(34), 'id')).fetchone()[0]}").fetchone()
                    if used:
                        dst.execute("DELETE FROM sqlite_sequence WHERE name = ?", (name,))
                        dst.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (name, last))
            for _name, sql in triggers:
                dst.execute(sql)
            dst.commit()
        finally:
            src.close()
        broken = dbapi.broken_references(dst)
        damage = dbapi.integrity_problem(dst)
        if broken or damage:
            raise RuntimeError(f"The backup failed its check: {damage or f'{len(broken)} rows refer to missing rows'}")
        dbapi.one_file(dst)
    return counts


def register_cli(app):
    import click

    @app.cli.command("pg-copy")
    @click.option("--check", is_flag=True, help="Only look for data that PostgreSQL would refuse; nothing is copied.")
    def pg_copy(check):
        """Copy this hospital's SQLite data to the empty PostgreSQL database named by HMS_COPY_DATABASE_URL. Stop the HIS first."""
        from ..security import chain_key
        if (app.config.get("DATABASE_URL") or "").strip():
            raise click.ClickException("HMS_DATABASE_URL is set: this copies from the SQLite file. Remove it for this command.")
        url = os.environ.get("HMS_COPY_DATABASE_URL", "").strip()
        if not url and not check:
            raise click.ClickException("Set HMS_COPY_DATABASE_URL to the address of the new, empty PostgreSQL database (without a password in it: use pgpass.conf).")
        folder = Path(app.config["DATABASE"]).parent / "pg_copy"
        folder.mkdir(exist_ok=True)
        try:
            found, report = run(app.config["DATABASE"], url, chain_key(), check, folder, click.echo)
        except (RuntimeError, dbapi.Error) as e:
            raise click.ClickException(str(e))
        for line in found:
            click.echo(f"  {line}")
        if found:
            raise click.ClickException(f"{len(found)} problem(s) to correct in the HIS first. Nothing was copied.")
        if check:
            return click.echo("Nothing in the data stands in the way of the copy.")
        click.echo(f"{sum(t['rows'] for t in report['tables'].values())} rows in {len(report['tables'])} tables copied and compared in {report['seconds']} s.")
        for label, value in report["totals"].items():
            click.echo(f"  {label}: {value:,}")
        a = report["audit"]
        click.echo(f"  Audit trail: {a['rows']} rows, " + ("intact" if a["ok"] else f"BROKEN at row {a['broken_id']} – as in the original"))
        click.echo(f"  Report: {report['file']}")
        if report["used_meanwhile"]:
            raise click.ClickException("The HIS was used during the copy, so the copy is already out of date. Stop the HIS, empty the new database and copy again.")
        click.echo("Keep the uploads folder and the secret key (instance/secret_key or HMS_SECRET_KEY): the new system needs the same ones.")
