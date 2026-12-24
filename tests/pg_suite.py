"""`pytest --postgres`: the application's own tests on the PostgreSQL test server (phase 57d-1b).

One database is set up once per run; before each test only the tables the last one wrote to are put back. That needs the test
server's administrator (tests only – the application itself connects as the ordinary test user), so it works with
`postgresql-test/scripts/local_server.py`. Tests about the SQLite file itself are skipped and counted."""
import inspect
import os
import re
import sys

import psycopg
from psycopg import sql

import pg_check
from hms import dbapi
from hms.pg import connection

ADMIN = "hms_local_admin"
SQLITE_ONLY = re.compile(r"init-db|holds_for_a_moment|sqlite3\.connect|DROP TABLE|DROP INDEX|ALTER TABLE|PRAGMA|sqlite_master|backup-db|backup_db|dr_bundle|dr-bundle|DR_STORE|S3Stub")

wrote, idle = set(), []
state = {}


class Reused(connection.Connection):
    """Opening a connection costs over 100 ms on Windows: closed ones are used again (a pool for the application is 57d-4)."""
    def execute(self, text, params=()):
        note(text)
        cur = super().execute(text, params)
        if state.get("reversed") and cur.description and unsorted(text) and from_the_application(sys._getframe(1)):
            return Backwards(cur)
        return cur

    def executemany(self, text, rows):
        note(text)
        return super().executemany(text, rows)

    def close(self):
        if not self.raw.closed:
            self.rollback()
            idle.append(self.raw)


class Backwards:
    """An answer without a promised order, in the opposite of the usual one: `--unsorted-reversed` finds code that relies on it."""
    def __init__(self, cur):
        self.rows, self.description, self.rowcount, self.lastrowid = cur.fetchall()[::-1], cur.description, -1, None

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def fetchall(self):
        out, self.rows = self.rows, []
        return out

    def __iter__(self):
        return iter(self.fetchall())


def unsorted(text, seen={}):
    if text not in seen:
        depth, found = 0, False
        words = [t.upper() for kind, t in dbapi._tokens(text) if kind not in ("space", "comment")]
        for a, b in zip(words, words[1:]):
            depth += {"(": 1, ")": -1}.get(a, 0)
            found = found or depth == 0 and (a, b) == ("ORDER", "BY")
        seen[text] = not found
    return seen[text]


def from_the_application(frame):
    return os.path.abspath(frame.f_code.co_filename).startswith(os.path.dirname(os.path.abspath(dbapi.__file__)))


def note(text):
    m = re.match(r"\s*(?:INSERT(?:\s+OR\s+\w+)?\s+INTO|UPDATE|DELETE\s+FROM)\s+\"?(\w+)", text, re.I)
    if m:
        wrote.add(m[1].lower())


def connect(url, _open=connection.connect):
    if idle:
        return Reused(idle.pop())
    return Reused(_open(url).raw)


def start(backwards=False):
    state["reversed"] = backwards
    url = pg_check.url()
    if not url:
        sys.exit("--postgres needs HMS_TEST_DATABASE_URL (postgresql-test/README.md)")
    connection.settings(url)  # refuses a database that isn't a test database
    connection.connect = connect
    os.environ["HMS_DATABASE_URL"] = url


def _admin():
    if "admin" not in state:
        info = connection.settings(pg_check.url())
        state["admin"] = psycopg.connect(host=info["host"], port=info["port"], dbname=info["dbname"], user=ADMIN, autocommit=True)
    return state["admin"]


def empty():
    db = _admin()
    db.execute("DROP SCHEMA IF EXISTS kept CASCADE")
    names = [r[0] for r in db.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")]
    for i in range(0, len(names), 25):
        db.execute(sql.SQL("DROP TABLE {} CASCADE").format(sql.SQL(", ").join(map(sql.Identifier, names[i:i + 25]))))


def keep():
    """Remember the freshly set up tables."""
    db = _admin()
    db.execute("CREATE SCHEMA kept")
    cols = {}
    for t, c, seq in db.execute("""SELECT c.relname, a.attname, pg_get_serial_sequence(format('%I', c.relname), a.attname)
                                   FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
                                   WHERE c.relkind = 'r' AND c.relnamespace = 'public'::regnamespace AND a.attgenerated = '' ORDER BY a.attnum"""):
        cols.setdefault(t, ([], []))[0].append(c)
        if seq:
            cols[t][1].append((seq, *db.execute(f"SELECT last_value, is_called FROM {seq}").fetchone()))
    for t, (names, _s) in cols.items():
        db.execute(sql.SQL("CREATE UNLOGGED TABLE kept.{} AS SELECT {} FROM public.{}").format(
            sql.Identifier(t), sql.SQL(", ").join(map(sql.Identifier, names)), sql.Identifier(t)))
    cascade = {}
    for child, parent in db.execute("""SELECT conrelid::regclass::text, confrelid::regclass::text FROM pg_constraint
                                       WHERE contype = 'f' AND confdeltype IN ('c', 'n') AND connamespace = 'public'::regnamespace"""):
        cascade.setdefault(parent, set()).add(child)
    state.update(cols=cols, cascade=cascade)
    wrote.clear()


def put_back():
    db, todo, tables = _admin(), list(wrote), set()
    while todo:
        t = todo.pop()
        if t in state["cols"] and t not in tables:
            tables.add(t)
            todo += state["cascade"].get(t, ())
    if tables:
        parts = ["SET LOCAL session_replication_role = replica"]  # no triggers, no foreign key checks
        for t in sorted(tables):
            names, seqs = state["cols"][t]
            c = ", ".join(f'"{n}"' for n in names)
            parts += [f'DELETE FROM public."{t}"', f'INSERT INTO public."{t}" ({c}) SELECT {c} FROM kept."{t}"']
            parts += [f"SELECT setval('{s}', {last}, {'true' if called else 'false'})" for s, last, called in seqs]
        parts.append("ALTER TABLE public.audit_log ENABLE TRIGGER USER")  # a test may have switched it off
        with db.transaction():
            db.execute("; ".join(parts))
    wrote.clear()


def before_test(item):
    import pytest
    fn = getattr(item, "function", None)
    if fn is None:
        return
    name = item.name
    if name.startswith(("test_dbapi_", "test_pg_")) or SQLITE_ONLY.search(inspect.getsource(fn)):
        pytest.skip("about the SQLite file")
    if "cols" not in state:
        empty()
        state["cols"] = None
    elif state["cols"]:
        put_back()


def after_setup():
    """The first `app` fixture filled the empty database: that is what every test starts from."""
    if "cols" in state and state["cols"] is None:
        keep()


def stop():
    for raw in idle:
        raw.close()
    if "admin" in state:
        if state.get("cols"):
            empty()
        state["admin"].close()
