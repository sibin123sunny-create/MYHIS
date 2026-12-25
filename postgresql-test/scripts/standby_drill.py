"""Switch-over drill (phase 57d-6): two throwaway PostgreSQL servers on this PC, the second a live copy of the first. The HIS's own
connection saves all the time; the main server is killed, the standby takes over, and the script counts what was lost.

    .venv/Scripts/python postgresql-test/scripts/standby_drill.py [--sync]

`--sync`: a save is only confirmed when the standby has it. Everything is made in .pytest_cache/drill and deleted at the end."""
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
BIN, HOME, PORTS = Path("D:/PostgreSQL/19/bin"), ROOT / ".pytest_cache" / "drill", (5434, 5435)
SYNC = "--sync" in sys.argv


def run(program, *args, check=True):
    code = subprocess.run([str(BIN / f"{program}.exe"), *map(str, args)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=open(HOME / "messages.log", "a"), creationflags=subprocess.CREATE_NO_WINDOW).returncode
    if check and code:
        sys.exit(f"{program} failed: see {HOME / 'messages.log'}")


def main():
    shutil.rmtree(HOME, ignore_errors=True)
    HOME.mkdir(parents=True)
    word, one, two = secrets.token_hex(16), HOME / "main", HOME / "standby"
    (HOME / "pw").write_text(word)
    os.environ["PGPASSWORD"] = word
    run("initdb", "-D", one, "-U", "drill_admin", "-A", "scram-sha-256", f"--pwfile={HOME / 'pw'}", "-E", "UTF8", "--locale=C",
        "--locale-provider=builtin", "--builtin-locale=C.UTF-8")
    with open(one / "postgresql.conf", "a") as f:
        f.write(f"\nlisten_addresses = 'localhost'\nport = {PORTS[0]}\nmax_locks_per_transaction = 256\nwal_level = replica\n")
    import psycopg
    try:
        run("pg_ctl", "start", "-w", "-D", one, "-l", HOME / "main.log")
        with psycopg.connect(host="localhost", port=PORTS[0], user="drill_admin", dbname="postgres", autocommit=True) as db:
            db.execute(psycopg.sql.SQL("CREATE ROLE hms_drill LOGIN PASSWORD {}").format(psycopg.sql.Literal(word)))
            db.execute("CREATE DATABASE hms_drill_test OWNER hms_drill")
        run("pg_basebackup", "-h", "localhost", "-p", PORTS[0], "-U", "drill_admin", "-D", two, "-R", "-C", "-S", "standby1", "-X", "stream")
        with open(two / "postgresql.conf", "a") as f:
            f.write(f"\nport = {PORTS[1]}\n")
        run("pg_ctl", "start", "-w", "-D", two, "-l", HOME / "standby.log")
        if SYNC:
            with psycopg.connect(host="localhost", port=PORTS[0], user="drill_admin", dbname="postgres", autocommit=True) as db:
                db.execute("ALTER SYSTEM SET synchronous_standby_names = '*'")
                db.execute("SELECT pg_reload_conf()")
        url = f"postgresql://hms_drill@localhost:{PORTS[0]},localhost:{PORTS[1]}/hms_drill_test"
        from hms import dbapi
        from hms.pg import connection, pool
        db = connection.connect(url)
        db.raw.execute("CREATE TABLE saves (id bigint PRIMARY KEY, at text)")
        db.close()
        confirmed, errors, stop, longest = [], [], threading.Event(), [0.0]

        def work():
            n, last = 0, time.time()
            while not stop.is_set():
                n += 1
                try:
                    db = pool.take(url)
                    try:
                        db.execute("INSERT INTO saves VALUES (?, 'x')", (n,))
                        db.commit()
                    finally:
                        db.close()
                    confirmed.append(n)
                    longest[0], last = max(longest[0], time.time() - last), time.time()
                except (dbapi.Error, psycopg.Error) as e:
                    errors.append(type(e).__name__)
                    time.sleep(0.2)
        t = threading.Thread(target=work)
        t.start()
        time.sleep(5)
        before = len(confirmed)
        run("pg_ctl", "stop", "-m", "immediate", "-D", one)  # as if the power failed
        time.sleep(3)  # the time in which someone, or Patroni, decides
        started = time.time()
        run("pg_ctl", "promote", "-w", "-D", two)
        promoted = time.time() - started
        time.sleep(6)
        stop.set()
        t.join()
        db = connection.connect(url)
        there = {r[0] for r in db.execute("SELECT id FROM saves")}
        db.close()
        pool.close_all()
        lost = [n for n in confirmed if n not in there]
        print(f"{'Synchronous' if SYNC else 'Asynchronous'}: {before} saves before the failure, {len(confirmed) - before} after it, {len(errors)} refused meanwhile.")
        print(f"The standby took over in {promoted:.1f} s; the longest time without a save was {longest[0]:.1f} s (3 s of it waiting for the decision).")
        print(f"Confirmed saves lost: {len(lost)}")
        return 1 if SYNC and lost or len(confirmed) == before else 0
    finally:
        for d in (one, two):
            run("pg_ctl", "stop", "-m", "immediate", "-D", d, check=False)
        shutil.rmtree(HOME, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
