"""A second PostgreSQL test server that needs no administrator password: port 5433, only this computer, made-up data only.

    .venv/Scripts/python postgresql-test/scripts/local_server.py start | stop | status

The first start makes it in .pytest_cache/pg. Its random passwords go straight to %APPDATA%/postgresql/pgpass.conf and are
never shown. It doesn't start with Windows."""
import os
import secrets
import socket
import subprocess
import sys
from pathlib import Path

BIN = Path("D:/PostgreSQL/19/bin")
HOME = Path(__file__).resolve().parents[2] / ".pytest_cache" / "pg"
DATA = HOME / "data"
PORT = 5433
ADMIN = "hms_local_admin"
PGPASS = Path(os.environ["APPDATA"]) / "postgresql" / "pgpass.conf"
SETTINGS = f"""
listen_addresses = 'localhost'
port = {PORT}
max_locks_per_transaction = 256
# Faster, and fine for data that can be made again. Never on a live server: a power cut could damage the database.
fsync = off
synchronous_commit = off
full_page_writes = off
"""


def run(program, *args, **more):
    # No pipes: on Windows the server would keep them open and the call would never return.
    return subprocess.run([str(BIN / program), *map(str, args)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          creationflags=subprocess.CREATE_NO_WINDOW, **more).returncode


def running():
    return run("pg_ctl.exe", "status", "-D", DATA, stderr=subprocess.DEVNULL) == 0


def remember(admin, tests):
    """Puts the two passwords in pgpass.conf; every line for another server stays."""
    PGPASS.parent.mkdir(parents=True, exist_ok=True)
    keep = [x for x in (PGPASS.read_text(encoding="utf-8").splitlines() if PGPASS.exists() else [])
            if x.strip() and not x.startswith(f"localhost:{PORT}:")]
    keep += [f"localhost:{PORT}:*:{ADMIN}:{admin}", f"localhost:{PORT}:*:hms_test_user:{tests}"]
    PGPASS.write_text("\n".join(keep) + "\n", encoding="utf-8")


def make():
    import psycopg
    from psycopg import sql
    # Another folder's test server on the port: making a second one would replace its saved passwords.
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            sys.exit(f"Port {PORT} is in use, probably by the test server of another project folder. Use that one; nothing was changed.")
    HOME.mkdir(parents=True, exist_ok=True)
    admin, tests = secrets.token_hex(24), secrets.token_hex(24)
    secret = HOME / "new.txt"
    secret.write_text(admin, encoding="ascii")
    try:
        if run("initdb.exe", "-D", DATA, "-U", ADMIN, "-A", "scram-sha-256", f"--pwfile={secret}", "-E", "UTF8",
               "--locale=C", "--locale-provider=builtin", "--builtin-locale=C.UTF-8"):
            sys.exit("The server could not be made (see the message above).")
    finally:
        secret.unlink(missing_ok=True)
    with open(DATA / "postgresql.conf", "a", encoding="utf-8") as f:
        f.write(SETTINGS)
    remember(admin, tests)
    launch()
    with psycopg.connect(host="localhost", port=PORT, dbname="postgres", user=ADMIN, password=admin, autocommit=True) as db:
        db.execute(sql.SQL("CREATE ROLE hms_test_user LOGIN PASSWORD {}").format(sql.Literal(tests)))
        db.execute("CREATE DATABASE hms_test OWNER hms_test_user")


def launch():
    if run("pg_ctl.exe", "start", "-w", "-D", DATA, "-l", HOME / "server.log"):
        sys.exit(f"The server did not start: see {HOME / 'server.log'}")


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "status"
    if what == "start" and not DATA.exists():
        make()
    elif what == "start" and not running():
        launch()
    elif what == "stop" and running():
        run("pg_ctl.exe", "stop", "-w", "-m", "fast", "-D", DATA)
    print(f"Test server on port {PORT}:", "running" if DATA.exists() and running() else "stopped")
