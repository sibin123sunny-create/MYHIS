"""The application's connection to PostgreSQL (phase 57d-1b, rules 16–25 in IMPLEMENTATION_PLAN.md).

It behaves like the SQLite connection of `dbapi.py`: the same calls, rows, values, errors and transaction rules, so the rest of
the application doesn't know which engine it runs on. Only this file imports psycopg, and only when the engine is PostgreSQL.
"""
import datetime as dt
import os
from contextlib import contextmanager
from functools import lru_cache

import psycopg
from psycopg import errors as pg_errors
from psycopg.adapt import Dumper, Loader
from psycopg.conninfo import conninfo_to_dict
from psycopg.pq import Format, TransactionStatus

from .. import dbapi

UNSHARED = {"user_sessions", "login_attempts"}  # one row per sign-in: written before a view starts
WRITER_LOCK = 5701     # advisory lock, the gate: alone by default, as SQLite; views marked `parallel_save` share it (57d-4)
CHAIN_LOCK = 5702      # held only while the audit rows are written, at the very end of a save
CLOCK_SECONDS = 10     # the server's clock may differ this much from this computer's
LOCAL = {"", "localhost", "127.0.0.1", "::1"}
READS = {"SELECT", "VALUES", "SHOW", "EXPLAIN", "TABLE", "SET"}


# ---------------------------------------------------------------- values

class _Untyped(Dumper):
    """Values travel without a type (oid 0): the column they meet decides, as in SQLite, and a value that doesn't fit is refused
    instead of being rounded. It is also how the statements were checked against the server (57d-3)."""
    def dump(self, obj):
        return str(obj).encode()


class _Whole(_Untyped):
    def dump(self, obj):
        return str(int(obj)).encode()  # True / False are 1 / 0


class _Decimal(_Untyped):
    def dump(self, obj):
        return (str(int(obj)) if obj.is_integer() and abs(obj) < 1e15 else repr(float(obj))).encode()


class _Moment(_Untyped):
    def dump(self, obj):
        return (obj.isoformat(" ") if isinstance(obj, dt.datetime) else obj.isoformat()).encode()


class _Flag(Loader):
    def load(self, data):
        return int(bytes(data) == b"t")


class _Number(Loader):
    """numeric comes from SUM / AVG of whole numbers: whole when it has no decimals, else float (rule 20)."""
    def load(self, data):
        text = bytes(data).decode()
        return int(text) if text.lstrip("-").isdigit() else float(text)


def _adapt(raw):
    for kind, dumper in ((int, _Whole), (bool, _Whole), (float, _Decimal), (dt.date, _Moment), (dt.datetime, _Moment)):
        raw.adapters.register_dumper(kind, dumper)
    raw.adapters.register_loader("bool", _Flag)
    raw.adapters.register_loader("numeric", _Number)


# ---------------------------------------------------------------- rows

class Row:
    """Like sqlite3.Row: by position or by name in any letter case, `keys()`, no `.get`. Of two columns with one name the first counts."""
    __slots__ = ("_values", "_names", "_at")

    def __init__(self, values, names, at):
        self._values, self._names, self._at = values, names, at

    def __getitem__(self, key):
        if isinstance(key, str):
            at = self._at.get(key)
            if at is None:
                at = self._at.get(key.lower())
                if at is None:
                    raise IndexError("No item with that key")
            return self._values[at]
        return self._values[key]

    def keys(self):
        return list(self._names)

    def __len__(self):
        return len(self._values)

    def __iter__(self):
        return iter(self._values)

    def __eq__(self, other):
        return isinstance(other, Row) and (self._names, self._values) == (other._names, other._values)

    def __hash__(self):
        return hash((tuple(self._names), self._values))


def _rows(cursor):
    names = [c.name for c in cursor.description or ()]
    at = {}
    for i, name in enumerate(names):
        at.setdefault(name.lower(), i)
    return lambda values: Row(tuple(values), names, at)


class Cursor:
    """What `execute` returns: only what sqlite3 cursors offer and the application uses."""
    def __init__(self, raw, lastrowid=None, rows=True):
        self._raw, self.lastrowid, self._rows = raw, lastrowid, rows and raw.description is not None

    @property
    def rowcount(self):
        return -1 if self._rows else self._raw.rowcount

    @property
    def description(self):
        return [(c.name,) + (None,) * 6 for c in self._raw.description] if self._rows else None

    def fetchone(self):
        return self._raw.fetchone() if self._rows else None

    def fetchall(self):
        return self._raw.fetchall() if self._rows else []

    def fetchmany(self, size=1):
        return self._raw.fetchmany(size) if self._rows else []

    def __iter__(self):
        return self

    def __next__(self):
        row = self.fetchone()
        if row is None:
            raise StopIteration
        return row

    def close(self):
        self._raw.close()


# ---------------------------------------------------------------- errors

def _error(e):
    """The same error class as on SQLite. The text names places only: PostgreSQL's own words repeat the row (patient data)."""
    if isinstance(e, (pg_errors.LockNotAvailable, pg_errors.DeadlockDetected)):
        return dbapi.Busy("database is locked")
    state, d = e.sqlstate or "", e.diag
    if state == "23000" and d.message_primary:  # our own triggers (triggers.sql)
        return dbapi.IntegrityError(d.message_primary)
    where = ", ".join(x for x in (d.table_name, d.column_name, d.constraint_name) if x)
    text = f"PostgreSQL {state or type(e).__name__}" + (f" ({where})" if where else "")
    if state[:2] in ("42", "0A", "25"):  # the statement itself is at fault: no values in these texts
        text += f": {d.message_primary}"
    if isinstance(e, psycopg.IntegrityError):
        return dbapi.IntegrityError(text)
    if isinstance(e, (psycopg.OperationalError, psycopg.ProgrammingError, psycopg.InternalError)):
        return dbapi.OperationalError(text)
    return dbapi.Error(text)


@contextmanager
def _same_errors():
    try:
        yield
    except psycopg.Error as e:
        raise _error(e) from None


# ---------------------------------------------------------------- statements

@lru_cache(maxsize=8192)
def _plan(sql):
    """(PostgreSQL text, does it write?, the table an INSERT fills when it doesn't already answer with rows)."""
    ranged, order = dbapi.with_day_ranges(sql)
    text = dbapi.to_postgres(ranged)
    words = [t.upper() for kind, t in dbapi._tokens(sql) if kind == "word"]
    first = words[0] if words else ""
    writes = first not in READS and not (first == "WITH" and not {"INSERT", "UPDATE", "DELETE"} & set(words))
    names = [t.strip('"') for kind, t in dbapi._tokens(sql) if kind in ("word", "name")]
    table = names[words.index("INTO") + 1].lower() if first == "INSERT" and "RETURNING" not in words else None
    return text, writes, table, order


class _Closed:
    """A connection that was given back may already serve another request: nothing may reach it through the old object."""
    def __getattr__(self, name):
        raise dbapi.Error("Cannot operate on a closed database.")


CLOSED = _Closed()


class Connection(dbapi.Savepoints):
    engine = "postgresql"
    _with_id = {}  # which tables have an id column, per database and schema: read once (rule 21)

    def __init__(self, raw, give_back=None):
        self.raw, self._give_back = raw, give_back
        self._audit = []  # rows waiting for the end of the save (security.chain_insert)

    @property
    def in_transaction(self):
        """This connection holds an open write (rule 6): the adapter opens a transaction only for writes."""
        return self.raw.info.transaction_status != TransactionStatus.IDLE

    def _run(self, text, params=()):
        with _same_errors():
            return self.raw.execute(text, tuple(params))  # always with parameters: %% is read alike (rule 22)

    def see(self, facility, facilities):
        """E2: the rows of `facilities` can be read and changed; a new row belongs to `facility`. Not inside a save: undoing it would undo this too."""
        if self.in_transaction:
            raise dbapi.OperationalError("the facility can't change during a save")
        self._run("SELECT set_config('hms.facility', %s, false), set_config('hms.facilities', %s, false)",
                  (str(facility or ""), "{" + ",".join(str(int(f)) for f in facilities) + "}"))
        self.facility = facility

    @contextmanager
    def reading(self, facilities):
        """E2-3: inside this block the rows of `facilities` can be read as well, not changed. For one patient's record and safety checks."""
        inside, before = self.in_transaction, self._readable
        self._set_readable("{" + ",".join(str(int(f)) for f in facilities) + "}")
        try:
            yield
        finally:
            try:
                self._set_readable(before or "")
            except dbapi.Error:
                if not inside:
                    raise
                self._readable = before or ""  # the save failed: undoing it sets this

    def _set_readable(self, value):
        self._run("SELECT set_config('hms.readable', %s, false)", (value,))
        self._readable = value

    _readable = None  # never widened on this connection
    facility = None  # of new rows; None: not chosen, or the whole group

    def number_on(self, table):
        """After a row with a given id: the next id follows it (SQLite does this by itself)."""
        self._run(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), (SELECT MAX(id) FROM {table}))")

    def begin_write(self):
        if self.in_transaction:
            raise dbapi.OperationalError("cannot start a transaction within a transaction")
        try:
            # Each statement sees what was committed before it (read committed), so the first read after the lock is up to date.
            self._run("BEGIN ISOLATION LEVEL READ COMMITTED")
            self._run(f"SELECT pg_advisory_xact_lock{'_shared' if self.parallel else ''}({WRITER_LOCK})")
        except dbapi.Error:
            self.rollback()
            raise

    def _hold(self, place, key):
        self._run("SELECT pg_advisory_xact_lock(%s::int, hashtext(%s))", (place, str(key)))

    def _hold_row(self, table, rid):
        return self._run(f"SELECT 1 FROM {table} WHERE id = %s FOR NO KEY UPDATE", (rid,)).fetchone() is not None

    def audit_later(self, row):
        """Written by `commit()`: the chain has one end, so whoever holds it makes every other save wait (57d-4 rule 3)."""
        self._audit.append(row)

    def _queued(self):
        return len(self._audit)

    def _forget(self, queued):
        del self._audit[queued:]

    def _tables_with_id(self):
        key = (self.raw.info.host, self.raw.info.port, self.raw.info.dbname, self._run("SELECT current_schema()").fetchone()[0])
        if key not in self._with_id:
            self._with_id[key] = {r[0] for r in self._run(
                """SELECT c.relname FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'id' AND NOT a.attisdropped
                   WHERE c.relkind = 'r' AND c.relnamespace = current_schema()::regnamespace""")}
        return self._with_id[key]

    def execute(self, sql, params=()):
        text, writes, table, order = _plan(sql)
        if order:
            params = tuple(params)
            params = [params[i] for i in order]
        if writes and dbapi.CHECK_LOCK_ORDER and self.parallel and not self._held and table not in UNSHARED and "SAVEPOINT" not in text:
            raise RuntimeError(f"a view that saves in parallel holds nothing (any more, after a commit): {text[:80]}")
        if writes and not self.in_transaction:
            self.begin_write()
        if table and table in self._tables_with_id():
            cur = self._run(text.rstrip().rstrip(";") + "\nRETURNING id", params)
            ids = cur.fetchall()
            return Cursor(cur, ids[-1][0] if ids else None, rows=False)
        return Cursor(self._run(text, params))

    def executemany(self, sql, rows):
        text, writes, _table, order = _plan(sql)
        if order:
            rows = [[r[i] for i in order] for r in map(tuple, rows)]
        if writes and not self.in_transaction:
            self.begin_write()
        cur = self.raw.cursor()
        with _same_errors():
            cur.executemany(text, [tuple(r) for r in rows])
        return Cursor(cur, rows=False)

    def commit(self):
        if self.raw.info.transaction_status == TransactionStatus.INERROR:
            # PostgreSQL would answer COMMIT by undoing everything, without an error.
            self.rollback()
            raise dbapi.OperationalError("nothing was saved: a statement of this transaction had failed")
        if self.in_transaction:
            try:
                if self._audit:
                    from ..security import write_chain
                    self._run(f"SELECT pg_advisory_xact_lock({CHAIN_LOCK})")
                    write_chain(self, self._audit)
                self._run("COMMIT")
            except BaseException:
                self.rollback()  # without its audit rows nothing is saved
                raise
        self._audit, self._held = [], ()

    def rollback(self):
        self._audit, self._held = [], ()
        if self.raw is not CLOSED and not self.raw.closed and self.in_transaction:
            self._run("ROLLBACK")
        if self._readable is not None and self.raw is not CLOSED and not self.raw.closed:
            self._set_readable(self._readable)  # a save begun inside `reading` and undone after it would bring the wide view back

    def close(self):
        raw = self.raw
        if raw is CLOSED:
            return
        try:
            self.rollback()
        except dbapi.Error:
            raw.close()
        self.raw = CLOSED
        if self._give_back and not raw.closed:
            self._give_back(raw)
        else:
            raw.close()


# ---------------------------------------------------------------- opening

def settings(url):
    """The connection's parameters. Away from this computer only an encrypted connection to a server with a valid certificate
    (rule 23), whatever the address says. A database for real use needs a conscious step (57d-6): HMS_POSTGRES_LIVE=yes, set after the
    copy, a backup and a restore were tried (README, *Moving to PostgreSQL*)."""
    try:
        info = conninfo_to_dict(url)
    except psycopg.Error:
        raise RuntimeError("HMS_DATABASE_URL is not a valid PostgreSQL address.") from None
    if not str(info.get("dbname") or "").endswith("_test") and os.environ.get("HMS_POSTGRES_LIVE") != "yes":
        raise RuntimeError("Without HMS_POSTGRES_LIVE=yes the name of the PostgreSQL database must end in _test. Set it only after the steps "
                           "in README, Moving to PostgreSQL. Remove HMS_DATABASE_URL to use SQLite.")
    hosts = str(info.get("host") or "").split(",") + str(info.get("hostaddr") or "").split(",")
    if not set(hosts) <= LOCAL:
        info["sslmode"] = "verify-full"
        info.setdefault("sslrootcert", "system")
    info.setdefault("connect_timeout", 10)
    if len(hosts) > 2:  # main server and standby in one address: always the one that accepts saves (57d-6)
        info.setdefault("target_session_attrs", "read-write")
    return info


def zone():
    """This computer's clock as a PostgreSQL time zone: the database's now_local() then equals Python's datetime.now()."""
    minutes = round(dt.datetime.now().astimezone().utcoffset().total_seconds() / 60)
    text = f"{abs(minutes) // 60:02}:{abs(minutes) % 60:02}"
    return f"<{'-' if minutes < 0 else '+'}{text.replace(':', '')}>{'+' if minutes < 0 else '-'}{text}"


connection_class = Connection  # the tests record what is written (tests/pg_suite.py)


def connect(url):
    """A new connection that is closed after use; the application takes its connections from `pool.py`."""
    info = settings(url)
    options = (f"{info.pop('options', None) or ''} -c hms.time_zone={zone()} -c lock_timeout={dbapi.BUSY_SECONDS}s "
               "-c default_transaction_isolation=read\\ committed -c client_min_messages=warning "
               "-c jit=off -c max_parallel_workers_per_gather=0")  # many short questions at once: helpers cost more than they save (57d-4c)
    try:
        raw = psycopg.connect(**info, options=options.strip(), autocommit=True, row_factory=_rows,
                              prepare_threshold=None)  # statements are not prepared on the server (57d-4 rule 9)
    except psycopg.Error:
        raise dbapi.OperationalError("No connection to the PostgreSQL server.") from None
    _adapt(raw)
    return connection_class(raw)


def check_server(db):
    """At start: the right server, a user without special rights (rule 23), and one clock."""
    raw = db.raw  # rolbypassrls: such a user would see every facility's rows (E2)
    if raw.info.server_version < 170000:
        raise RuntimeError("PostgreSQL 17 or later is required.")
    if raw.execute("SELECT rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls FROM pg_roles WHERE rolname = current_user").fetchone()[0]:
        raise RuntimeError("The PostgreSQL user of the HIS must not be an administrator (no superuser, create role, create database).")
    there = raw.execute("SELECT to_char(clock_timestamp() AT TIME ZONE current_setting('hms.time_zone'), 'YYYY-MM-DD HH24:MI:SS')").fetchone()[0]
    apart = abs((dt.datetime.now() - dt.datetime.fromisoformat(there)).total_seconds())
    if apart > CLOCK_SECONDS:
        raise RuntimeError(f"The clocks of the PostgreSQL server and this computer differ by {apart:.0f} seconds. Correct them first.")
