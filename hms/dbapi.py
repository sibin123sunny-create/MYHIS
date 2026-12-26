"""The one door to the database (phase 57d-1a, rules in IMPLEMENTATION_PLAN.md).

Only this file imports `sqlite3`. The SQL in the application stays as written, with `?` placeholders; `connect()` returns
a normal SQLite connection with two additions, `begin_write()` and `savepoint()`, or – when HMS_DATABASE_URL is set – a
PostgreSQL connection that behaves alike (`hms/pg/connection.py`, 57d-1b); `to_postgres()` translates the SQL for it.

`db.in_transaction` means "this connection holds an open write": False after a SELECT, True after an INSERT, False after
commit and rollback. The audit trail relies on it (security.chain_insert / log_view).
"""
import re
import sqlite3
import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

Error = sqlite3.Error
IntegrityError = sqlite3.IntegrityError
OperationalError = sqlite3.OperationalError
Row = sqlite3.Row

BUSY_SECONDS = 10          # wait for another writer instead of failing with "database is locked"
MIN_SQLITE = (3, 39, 0)    # IS [NOT] DISTINCT FROM



class Busy(OperationalError):
    """Another save held what this one needs for too long, or two saves waited for each other (PostgreSQL)."""


def is_busy(e):
    return isinstance(e, Busy) or isinstance(e, OperationalError) and "locked" in str(e)


def outside_call(db):
    """Call this right before talking to another system (NPHIES, ZATCA, an interface engine, off-site storage): with a save open,
    every other user would wait for the answer (57d-4 rule 7)."""
    if db.in_transaction:
        raise RuntimeError("commit before calling another system: an open save makes every other user wait for the answer")


# ---------------------------------------------------------------- which engine

def check_engine(url, version=None):
    """'sqlite' or 'postgresql', or RuntimeError with a message that is safe to print: the URL holds a password, so no part of it is
    repeated (a badly written URL can carry the password in any of its parts)."""
    url = (url or "").strip()
    if url:
        if re.match(r"postgres(ql)?://", url, re.I):
            try:
                from .pg import connection
            except ImportError:
                raise RuntimeError("PostgreSQL needs the Python library psycopg (pip install \"psycopg[binary]\").") from None
            connection.settings(url)
            return "postgresql"
        raise RuntimeError("HMS_DATABASE_URL is not recognised. Remove it to use SQLite.")
    if (version or sqlite3.sqlite_version_info) < MIN_SQLITE:
        raise RuntimeError(f"SQLite {'.'.join(map(str, MIN_SQLITE))} or later is required "
                           f"(this Python has {sqlite3.sqlite_version}).")
    return "sqlite"


# ---------------------------------------------------------------- connections

# Things a save may lock, in the only order allowed (57d-4 rule 5): two saves that take them alike can never wait for each other.
LOCK_ORDER = ("patient", "visit", "document", "place", "stock", "series", "einvoice")
ROW_LOCKS = {"patients": "patient", "encounters": "visit", "admissions": "visit", "ip_beds": "place", "ip_rooms": "place",
             "number_series": "series"}  # any other table: a document (bill, claim, order, shift …)
CHECK_LOCK_ORDER = False  # the tests switch it on
_SERIES_PAIRS = set()     # tests: which number series was taken before which other one


class Savepoints:
    """For both engines."""
    _savepoints = 0
    parallel = False  # may save beside other marked views (db.parallel_save); set before the first statement, never changed later
    _held = ()        # (place in LOCK_ORDER, key) of this transaction's locks

    def _queued(self):
        return 0

    def _forget(self, queued):
        pass

    def lock(self, kind, key):
        """Hold `key` (a number or a short text) of `kind` until the commit; others who ask for it wait. Take it before reading
        what you are about to change. It opens the write transaction if none is open."""
        if not self.in_transaction:
            self.begin_write()
        self._in_order(kind, key)
        self._hold(LOCK_ORDER.index(kind), key)

    def lock_row(self, table, rid):
        """Hold one row until the commit; False when it doesn't exist. Others can still read it and add rows that refer to it."""
        if not self.in_transaction:
            self.begin_write()
        self._in_order(ROW_LOCKS.get(table, "document"), (table, rid))
        return self._hold_row(_name(table), rid)

    def must_hold(self, kind, key):
        """Where shared things are changed: in the tests, a marked view that forgot to hold them fails here (57d-4b)."""
        table, key = key if isinstance(key, tuple) else ("", key)
        if CHECK_LOCK_ORDER and self.parallel and (LOCK_ORDER.index(kind), (table, isinstance(key, str), key)) not in self._held:
            raise RuntimeError(f"{kind} {table} {key} is changed by a view that saves in parallel without holding it")

    def series_taken(self, key):
        """`numbering.take` holds the series' row by its UPDATE; this only tells the order check. Nothing else is locked after a number."""
        self._in_order("series", key)

    def _in_order(self, kind, key):
        table, key = key if isinstance(key, tuple) else ("", key)
        mine = (LOCK_ORDER.index(kind), (table, isinstance(key, str), key))
        if mine in self._held:
            return
        if CHECK_LOCK_ORDER and self.parallel and kind == "series":  # no fixed order among them, but always the same one
            for place, (_table, _text, earlier) in self._held:
                if place == mine[0]:
                    if (key, earlier) in _SERIES_PAIRS:
                        raise RuntimeError(f"number series {earlier} and {key} are taken in both orders")
                    _SERIES_PAIRS.add((earlier, key))
        if CHECK_LOCK_ORDER and self.parallel and self._held and (
                mine[0] < max(self._held)[0] if kind == "series" else mine < max(self._held)):
            raise RuntimeError(f"lock {kind} {key} taken after {LOCK_ORDER[max(self._held)[0]]}: see LOCK_ORDER")
        self._held += (mine,)

    @contextmanager
    def savepoint(self):
        """Undo only this block when it fails, then pass the error on: put `try / except` around the `with`, never
        inside it. Without an open transaction one is started and left open for the caller to commit (rolled back when
        the block fails). The block must not commit."""
        own = not self.in_transaction
        if own:
            self.begin_write()
        queued = self._queued()
        self._savepoints += 1
        name = f"hms_sp{self._savepoints}"
        self.execute(f"SAVEPOINT {name}")
        try:
            yield self
        except BaseException:
            if self.in_transaction:  # some errors (disk full) already rolled everything back
                if own:
                    self.rollback()
                else:
                    self.execute(f"ROLLBACK TO {name}")
                    self.execute(f"RELEASE {name}")
                    self._forget(queued)
            raise
        self.execute(f"RELEASE {name}")


class Connection(Savepoints, sqlite3.Connection):
    engine = "sqlite"
    facility = 1  # SQLite holds one (E2)

    def begin_write(self):
        """Take the write lock now, before the first read (views read then write: document numbers, stock, the audit
        chain). Fails when a transaction is already open."""
        self.execute("BEGIN IMMEDIATE")

    # SQLite has one writer at a time: an open write transaction already holds everything
    def _hold(self, place, key):
        pass

    def _hold_row(self, table, rid):
        return self.execute(f"SELECT 1 FROM {table} WHERE id = ?", (rid,)).fetchone() is not None

    def commit(self):
        super().commit()
        self._held = ()

    def rollback(self):
        super().rollback()
        self._held = ()


connection_class = Connection  # the SQL report of the tests replaces it (tests/sql_report.py)


def connect(path, url=""):
    """The live database: SQLite at `path`, or the PostgreSQL database `url` names."""
    if (url or "").strip():
        from .pg import pool
        return pool.take(url)
    db = sqlite3.connect(path, timeout=BUSY_SECONDS, factory=connection_class)
    db.row_factory = Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def open_file(path, readonly=False, timeout=5):
    """A database file as it is (backups, recovery bundles): no settings are changed."""
    if readonly:
        return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=timeout)
    return sqlite3.connect(path, timeout=timeout)


# ---------------------------------------------------------------- looking at the schema

def _name(table):
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", table or ""):
        raise ValueError(f"Not a table name: {table!r}")
    return table


def _on_postgres(db):
    return getattr(db, "engine", "sqlite") == "postgresql"  # `open_file` answers plain SQLite connections


def table_names(db):
    if _on_postgres(db):
        return {r[0] for r in db.execute("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")}
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def index_names(db):
    if _on_postgres(db):
        return {r[0] for r in db.execute("SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()")}
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}


def table_exists(db, table):
    if _on_postgres(db):
        return db.execute("SELECT 1 FROM pg_tables WHERE schemaname = current_schema() AND tablename = ?", (_name(table),)).fetchone() is not None
    return db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (_name(table),)).fetchone() is not None


def columns(db, table):
    """{column: declared type} in table order; empty when the table doesn't exist."""
    if _on_postgres(db):
        return {r[0]: r[1] for r in db.execute("""SELECT column_name, data_type FROM information_schema.columns
                                                  WHERE table_schema = current_schema() AND table_name = ? ORDER BY ordinal_position""",
                                               (_name(table),))}
    return {r[1]: r[2] for r in db.execute(f"PRAGMA table_info({_name(table)})")}


def integrity_problem(db):
    """None, or what the engine's own check found."""
    found = db.execute("PRAGMA integrity_check").fetchone()[0]
    return None if found == "ok" else found


def triggers(db):
    """[(name, definition)] of a SQLite file."""
    return [tuple(r) for r in db.execute("SELECT name, sql FROM sqlite_master WHERE type = 'trigger'")]


def check_references(db, on):
    """Outside a transaction; SQLite only."""
    db.execute(f"PRAGMA foreign_keys = {'ON' if on else 'OFF'}")


def keys_per_facility(db):
    """A backup file of several facilities (E2 rule 6): what is unique per facility there (`facility_map.PER_FACILITY`) must be so in the
    file too, or a second hospital's settings, stations and privileges would not fit. For an empty file, outside a transaction."""
    from .facility_map import PER_FACILITY
    for table, key in PER_FACILITY.items():
        sql = db.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()[0]
        extra = [r[0] for r in db.execute("SELECT sql FROM sqlite_master WHERE type IN ('index', 'trigger') AND tbl_name = ? AND sql IS NOT NULL", (table,))]
        whole = re.compile(rf",?\s*(UNIQUE|PRIMARY KEY)\s*\({re.escape(key).replace(', ', r',\s*').replace(chr(92) + ' ', r'\s*')}\)")
        kind, new = "UNIQUE", whole.sub("", sql)
        if new == sql:
            new = re.sub(rf"(\n\s*{key}\s[^\n]*?)\s(UNIQUE|PRIMARY KEY)\b", r"\1", sql, count=1)
        if new == sql:
            raise RuntimeError(f"{table}: the rule for ({key}) wasn't found")
        if "PRIMARY KEY" not in new:
            kind = "PRIMARY KEY"
        db.execute(f"DROP TABLE {table}")
        db.execute(f"{new[:new.rindex(')')]}\n, {kind} (facility_id, {key}))")
        for x in extra:
            db.execute(x)


def one_file(db):
    """A SQLite file without companions (-wal, -shm): it can be copied and moved."""
    db.execute("PRAGMA journal_mode = DELETE")


def empty_tables(db, names, then, made_by=()):
    """Empties these tables of a file nobody uses (hms/data_types.py) in one transaction. A kept row that pointed at a cleared one points at nothing,
    or at user 1 where a user is required. `made_by`: (kept table, query of ids) – kept rows that only exist because of a cleared one go too, with what
    can't be without them. `then()` runs before the triggers are back. Afterwards the free space, which still holds the old rows, is removed.
    Returns {kept table: rows that went}."""
    gone, links = {}, {}

    def remove(table, ids):
        for i in ids:
            for t, col, required in links.get(table, ()):
                if required:
                    remove(t, [r[0] for r in db.execute(f'SELECT rowid FROM {t} WHERE "{col}" = ?', (i,)).fetchall()])
                else:
                    db.execute(f'UPDATE {t} SET "{col}" = NULL WHERE "{col}" = ?', (i,))
            gone[table] = gone.get(table, 0) + db.execute(f"DELETE FROM {table} WHERE rowid = ?", (i,)).rowcount
    names, refs = {_name(t) for t in names}, []
    db.commit()
    db.execute("PRAGMA foreign_keys = OFF")
    for t in table_names(db):
        if t in names or t.startswith("sqlite_"):
            continue
        required = {r[1] for r in db.execute(f"PRAGMA table_info({t})") if r[3]}
        for r in db.execute(f"PRAGMA foreign_key_list({t})").fetchall():
            to, col = r[2], r[3]
            if to in names:
                if col in required and to != "users":
                    raise RuntimeError(f"{t}.{col} needs a row of {to}")
                refs.append((t, col, col in required))
            else:
                links.setdefault(to, []).append((t, col, col in required))
    had = triggers(db)
    db.execute("BEGIN IMMEDIATE")
    try:
        for name, _sql in had:
            db.execute(f'DROP TRIGGER "{name}"')
        for t, query in made_by:
            remove(_name(t), [r[0] for r in db.execute(query).fetchall()])
        for t, col, required in refs:
            db.execute(f'UPDATE {t} SET "{col}" = {1 if required else "NULL"} WHERE "{col}" IS NOT NULL')
        for t in sorted(names):
            db.execute(f"DELETE FROM {t}")
            db.execute("DELETE FROM sqlite_sequence WHERE name = ?", (t,))
        then()
        for _name_, sql in had:
            db.execute(sql)
        broken = broken_references(db)
        if broken:
            raise RuntimeError(f"rows still point at cleared data: {broken[:5]}")
        db.commit()
    except BaseException:
        db.rollback()
        raise
    db.execute("VACUUM")
    problem = integrity_problem(db)
    if problem:
        raise RuntimeError(f"the cleared copy is damaged: {problem}")
    return gone


def put_in_place(source, target):
    """The file `source` becomes the content of the database `target`, all or nothing; refused while someone is saving.
    False: it is in place, but another program still reads the old content (in the log file beside the database)."""
    src, dst = open_file(source), open_file(target, timeout=5)
    end = time.monotonic() + 30

    def progress(status, _left, _total):
        if status != sqlite3.SQLITE_DONE and time.monotonic() > end:  # `backup` itself would wait for the other one for ever
            raise RuntimeError("the database is in use")
    try:
        dst.execute("BEGIN IMMEDIATE")  # nobody is saving now
        dst.rollback()
        src.backup(dst, progress=progress)
        return not dst.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]  # the log beside the database still held the old rows
    finally:
        dst.close()
        src.close()


def broken_references(db):
    """[(table, row, the table it refers to)] of a SQLite file: rows that point to nothing."""
    return [(r[0], r[1], r[2]) for r in db.execute("PRAGMA foreign_key_check")]


# ---------------------------------------------------------------- SQLite SQL → PostgreSQL SQL

class UntranslatedSQL(ValueError):
    """SQL that PostgreSQL would refuse or, worse, understand differently: to be rewritten in 57d-3."""


_TOKEN = re.compile(r"""(?P<space>\s+)
    |(?P<comment>--[^\n]*|/\*.*?\*/)
    |(?P<text>'(?:[^']|'')*')
    |(?P<name>"(?:[^"]|"")*")
    |(?P<word>[^\W\d]\w*)
    |(?P<number>\d+(?:\.\d+)?|\.\d+)
    |(?P<op>\|\||==|<>|!=|<=|>=|<<|>>|[-+*/%<>=(),.;?~&|])""", re.X | re.S)

# Dates are text in both databases, so date() / datetime() / julianday() become functions of ours with SQLite's answers
# (created in 57d-2; `tests/sql_report.py` holds the reference versions and DATE_CASES the values they must give).
_DATES = {"DATE": "day_of", "DATETIME": "time_of", "JULIANDAY": "julian_day"}
_SHIFT = re.compile(r"'[+-]?\d+(\.\d+)? (second|minute|hour|day|month|year)s?'", re.I)
# round_to(x, n) is ours too (57d-2): PostgreSQL's round() with decimals takes no double precision
_TWO_VALUES = {"MAX": "GREATEST", "MIN": "LEAST", "ROUND": "round_to"}
_FUNCTIONS = {"STRFTIME", "UNIXEPOCH", "TIME", "IFNULL", "INSTR", "PRINTF", "TYPEOF", "TOTAL",
              "LAST_INSERT_ROWID", "CHAR", "HEX", "QUOTE", "ZEROBLOB", "IIF", "UNICODE", "CHANGES"}
_WORDS = {"GLOB": "GLOB", "PRAGMA": "PRAGMA", "SQLITE_MASTER": "sqlite_master",
          "ROWID": "rowid", "REGEXP": "REGEXP", "INDEXED": "INDEXED BY", "ATTACH": "ATTACH"}
_AFTER_ORDER = {"LIMIT", "OFFSET", "UNION", "EXCEPT", "INTERSECT", "ROWS", "RANGE", "ON", "RETURNING"}
_COMPARE = {"=", "<>", "!=", "<", ">", "<=", ">=", "IS", "IN", "AND", "OR", "NOT", "BETWEEN", "LIKE", "EXISTS"}


def _tokens(sql):
    out, pos = [], 0
    while pos < len(sql):
        m = _TOKEN.match(sql, pos)
        if m is None:
            raise UntranslatedSQL(f"unknown character or open quote: {sql[pos]!r}")
        out.append((m.lastgroup, m.group()))
        pos = m.end()
    return out


# Columns of the growing tables whose lists ask for a day (scripts/make_pg_schema.py, DAYS)
DAY_COLUMNS = {"ENCOUNTER_AT", "BILL_AT", "PAID_AT", "AUTHORISED_AT", "COLLECTED_AT", "AT", "ORDERED_AT"}


@lru_cache(maxsize=8192)
def with_day_ranges(sql):
    """`date(e.encounter_at) = ?` → `(date(e.encounter_at) = ? AND e.encounter_at >= ? AND e.encounter_at < ? || '~')`: the same rows, but
    PostgreSQL may use an index for the plain comparison while the facility filter is on; for a function of ours it may not (E2-1 rule 5).
    Returns (statement, which value goes to which placeholder – None when nothing changed)."""
    toks = [t for t in _tokens(sql) if t[0] not in ("space", "comment")]
    words = [t.upper() if k == "word" else t for k, t in toks]
    at = lambda i: words[i] if 0 <= i < len(words) else ""

    def value(i):
        """The end of a value without columns at i, or None."""
        if at(i) == "?" or i < len(toks) and toks[i][0] == "text":
            end = i + 1
        elif at(i) == "DATE" and at(i + 1) == "(":
            depth, end = 0, i + 1
            while True:
                if end >= len(words) or toks[end][0] == "word" and at(end) != "DATE":
                    return None
                depth += {"(": 1, ")": -1}.get(at(end), 0)
                end += 1
                if depth == 0:
                    break
        else:
            return None
        return None if at(end) in ("||", "+", "-", "*", "/", ".") else end

    out, order, i, marks, changed = [], [], 0, 0, False

    def put(a, b, first):
        """The tokens a … b; `first` = the number of the first placeholder among them."""
        for j in range(a, b):
            out.append(toks[j][1])
            if at(j) == "?":
                order.append(first)
                first += 1
        return first

    while i < len(toks):
        j = i + 2
        if at(j + 1) == ".":
            j += 2
        if not (at(i) == "DATE" and at(i + 1) == "(" and at(j) in DAY_COLUMNS and at(j + 1) == ")" and at(i - 1) in ("WHERE", "AND", "ON", "(")):
            marks, i = put(i, i + 1, marks), i + 1
            continue
        op, low, high = at(j + 2), j + 3, None
        end = value(low) if op in ("=", ">=", "<=", "<", ">", "BETWEEN") else None
        if end and op == "BETWEEN":
            high = end + 1
            end = value(high) if at(end) == "AND" else None
        if not end:
            marks, i = put(i, i + 1, marks), i + 1
            continue
        column, changed = "".join(toks[k][1] for k in range(i + 2, j + 1)), True
        start = marks
        out.append("(")
        marks = put(i, end, marks)
        second = start + words[low:high - 1].count("?") if high else start
        if op in ("=", ">=", ">", "BETWEEN"):
            out.extend(["AND", column, ">="])
            put(low, high - 1 if high else end, start)
        if op != ">=" and op != ">":
            out.extend(["AND", column, "<"])
            put(high or low, end, second)
            if op != "<":
                out.append("|| '~'")
        out.append(")")
        i = end
    return (" ".join(out), tuple(order)) if changed else (sql, None)


@lru_cache(maxsize=8192)
def to_postgres(sql):
    """The same statement for PostgreSQL (psycopg placeholders). Raises UntranslatedSQL for a construct it knows it
    can't translate. It can't see everything: a loose GROUP BY, a whole number used as a condition and the types of
    values need PostgreSQL itself (`pytest --sql-report` with HMS_TEST_DATABASE_URL asks it)."""
    toks = _tokens(sql)
    sig = [i for i, (kind, _t) in enumerate(toks) if kind not in ("space", "comment")]  # what counts
    words = [toks[i][1].upper() if toks[i][0] == "word" else toks[i][1] for i in sig]
    kinds = [toks[i][0] for i in sig]
    out = [t.replace("%", "%%") for _k, t in toks]
    pre, post = [""] * len(toks), [""] * len(toks)  # brackets added around a token (calls inside calls)
    ignore = False
    if words[:1] == ["INSERT"] and "CONFLICT" in words:
        from .facility_map import PER_FACILITY
        own = PER_FACILITY.get(words[words.index("INTO") + 1].strip('"').lower())  # the key holds the facility there (E2-1 rule 7)
        n = words.index("CONFLICT") + 1
        if own and words[n:n + 1] == ["("] and " ".join(words[n + 1:words.index(")", n)]).lower().replace(" ,", ",") == own:
            post[sig[n]] = "facility_id, "

    def at(n):
        return words[n] if 0 <= n < len(words) else ""

    def arguments(n):
        """For the '(' at n: (closing index, positions of the commas at its own level, words at its own level)."""
        depth, commas, own = 0, [], []
        for j in range(n, len(words)):
            if kinds[j] == "op" and words[j] == "(":
                depth += 1
            elif kinds[j] == "op" and words[j] == ")":
                depth -= 1
                if depth == 0:
                    return j, commas, own
            elif depth == 1:
                own.append(words[j])
                if kinds[j] == "op" and words[j] == ",":
                    commas.append(j)
        raise UntranslatedSQL("a bracket is not closed")

    def replace(first, last, text):
        for i in range(sig[first], sig[last] + 1):
            out[i] = ""
        out[sig[first]] = text

    def dates(n, w):
        """date(x, shift, …) → day_of(time_shift(x, shift)); 'now', 'localtime' → now_local()."""
        close, commas, _own = arguments(n + 1)
        starts, ends = [n + 2] + [c + 1 for c in commas], [c - 1 for c in commas] + [close - 1]
        args = [words[a:b + 1] for a, b in zip(starts, ends)]
        shifts = list(range(1, len(args)))
        if args[0] == ["'now'"]:
            if len(args) < 2 or args[1] != ["'localtime'"]:
                raise UntranslatedSQL(f"{w.lower()}() in UTC")
            shifts = shifts[1:]
            if not shifts and w != "JULIANDAY":
                replace(n, close, "now_local()" if w == "DATETIME" else "today_local()")
                return
            replace(n + 2, ends[1], "now_local()")
            ends[0] = n + 2
        for s in shifts:
            text = args[s][0] if len(args[s]) == 1 and args[s][0].startswith("'") else None
            if not args[s] or text is not None and not _SHIFT.fullmatch(text):
                raise UntranslatedSQL(f"{w.lower()}() with {text}")
        name = _DATES[w]
        if w == "DATETIME" and shifts:  # time_shift() already answers with date and time
            name = ""
        out[sig[n]] = name
        pre[sig[starts[0]]] += "time_shift(" * len(shifts)
        for s in shifts:
            post[sig[ends[s]]] = ")" + post[sig[ends[s]]]

    def blank_order(n):
        """ORDER BY at n: SQLite puts NULL before every value, PostgreSQL after it. An id is left as it is: it is never
        NULL (unless its table is joined with LEFT), and PostgreSQL uses its index only in the plain order."""
        depth, last, j = 0, n + 1, n + 2
        while True:
            w = at(j)
            if depth == 0 and (w in ("", ",", ")", ";") or kinds[j] == "word" and w in _AFTER_ORDER):
                item = words[last + 1:j]
                if item and item[-1] in ("ASC", "DESC"):
                    item = item[:-1]
                name = ".".join(item[::2]) if item[1::2] in ([], ["."]) else ""
                if name != "ID" and not name.endswith(".ID") or name.rpartition(".")[0] in outer or (name == "ID" and outer):
                    post[sig[j - 1]] += " NULLS LAST" if at(j - 1) == "DESC" else " NULLS FIRST"
                last = j
                if w != ",":
                    return
            depth += {"(": 1, ")": -1}.get(w, 0)
            j += 1

    outer = set()  # names of the tables joined with LEFT
    for n, w in enumerate(words):
        if w == "JOIN" and ("LEFT" in (at(n - 1), at(n - 2))):
            end = arguments(n + 1)[0] if at(n + 1) == "(" else n + 1
            outer.add(at(end))
            outer.add(at(end + 2) if at(end + 1) == "AS" else at(end + 1))
    if at(0) in ("CREATE", "ALTER", "DROP") and words[1:6:2] != ["TABLE", "ENABLE", "USER"] and words[1:6:2] != ["TABLE", "DISABLE", "USER"]:
        raise UntranslatedSQL("schema statement (57d-2)")
    for n, w in enumerate(words):
        if kinds[n] == "op":
            if w == "?":
                if n + 1 < len(sig) and kinds[n + 1] == "number" and sig[n + 1] == sig[n] + 1:
                    raise UntranslatedSQL("numbered placeholder")
                out[sig[n]] = "%s"
            elif w == "==":
                raise UntranslatedSQL("==")
            continue
        if kinds[n] != "word" or at(n - 1) == "." and w not in ("ROWID",):
            continue
        call = at(n + 1) == "("
        if w in _WORDS:
            raise UntranslatedSQL(_WORDS[w])
        if w == "COLLATE":  # x = ? COLLATE NOCASE → lower(x) = lower(?)
            first = n - 5 if at(n - 4) == "." else n - 3
            if (at(n + 1) != "NOCASE" or at(n - 1) != "?" or at(n - 2) not in ("=", "!=", "<>") or kinds[max(n - 3, 0)] != "word"
                    or at(first - 1) not in ("WHERE", "AND", "OR", "ON", "NOT", "WHEN", "(") or at(n + 2) in ("||", "+", "-", "*", "/")):
                raise UntranslatedSQL("COLLATE (only: column = ? COLLATE NOCASE)")
            replace(n, n + 1, "")
            for a, b in ((first, n - 3), (n - 1, n - 1)):
                pre[sig[a]] += "lower("
                post[sig[b]] = ")" + post[sig[b]]
        elif w == "LIKE":  # blind to letter case, as in SQLite; a backslash is an ordinary character there
            end = at(n + 2)
            if not (at(n + 1) == "?" or kinds[n + 1:n + 2] == ["text"]) or end in ("||", "+", "-", "*", "/", "ESCAPE", "COLLATE"):
                raise UntranslatedSQL("LIKE with a built pattern, ESCAPE or COLLATE")
            out[sig[n]] = "ILIKE"
            post[sig[n + 1]] = " ESCAPE ''" + post[sig[n + 1]]
        elif call and (w in _FUNCTIONS or w.startswith("JSON_")):
            raise UntranslatedSQL(w.lower() + "()")
        if w == "OR" and at(n - 1) in ("INSERT", "UPDATE") and n == 1:
            if at(0) != "INSERT" or at(2) != "IGNORE":
                raise UntranslatedSQL(f"{at(0)} OR {at(2)}")
            ignore = True
            replace(1, 2, "")
        elif w == "BEGIN" and at(n + 1) in ("IMMEDIATE", "EXCLUSIVE", "DEFERRED"):
            raise UntranslatedSQL("BEGIN " + at(n + 1))
        elif w == "IS":
            nxt = at(n + 2) if at(n + 1) == "NOT" else at(n + 1)
            if nxt not in ("NULL", "DISTINCT", "TRUE", "FALSE"):
                raise UntranslatedSQL("IS with a value (use IS [NOT] DISTINCT FROM)")
            if nxt == "NULL" and at(n - 1) == "?":  # PostgreSQL asks for the type of the value
                pre[sig[n - 1]] += "CAST("
                post[sig[n - 1]] = " AS TEXT)" + post[sig[n - 1]]
        elif w == "AS" and at(n + 1) == "REAL":
            raise UntranslatedSQL("CAST AS REAL (half the precision)")
        elif call and w in _DATES:
            dates(n, w)
        elif call and w == "CAST":  # SQLite cuts the decimals off, PostgreSQL rounds
            close, _commas, own = arguments(n + 1)
            if words[close - 2:close] == ["AS", "INTEGER"]:
                if set(own) & {"+", "-", "*", "/"}:
                    pre[sig[n + 2]] += "trunc("
                    post[sig[close - 3]] = ")" + post[sig[close - 3]]
                elif at(n + 2) not in ("REPLACE", "SUBSTR"):  # digits taken from a text are read alike
                    raise UntranslatedSQL("CAST AS INTEGER (cut off or rounded)")
        elif call and w in _TWO_VALUES:  # max(a, b): not for NULL, which SQLite answers with NULL and PostgreSQL leaves out
            if arguments(n + 1)[1]:
                out[sig[n]] = _TWO_VALUES[w]
        elif call and w == "GROUP_CONCAT":  # text only; an order that matters comes from a sorted subquery
            close, commas, _own = arguments(n + 1)
            out[sig[n]] = "string_agg"
            if not commas:
                post[sig[close - 1]] += ", ','"
        elif call and w == "SUM":  # SUM(a = b) counts: PostgreSQL has no sum of true / false
            close, _commas, own = arguments(n + 1)
            if "CASE" not in own and _COMPARE & set(own):
                pre[sig[n + 2]] += "CAST(("
                post[sig[close - 1]] = ") AS INTEGER)" + post[sig[close - 1]]
        elif w in ("FROM", "JOIN") and call and at(n + 2) == "SELECT":  # needed before PostgreSQL 16
            after = arguments(n + 1)[0] + 1
            if kinds[after:after + 1] != ["word"] or at(after) in ("WHERE", "GROUP", "ORDER", "LIMIT", "HAVING", "UNION", "ON", "JOIN",
                                                                  "LEFT", "INNER", "CROSS"):
                raise UntranslatedSQL("subquery without a name")
        elif w == "HAVING":  # PostgreSQL doesn't know the names given with AS there
            names = {words[j + 1] for j in range(len(words) - 1) if words[j] == "AS" and kinds[j + 1] == "word"}
            depth = 0
            for j in range(n + 1, len(words)):
                depth += {"(": 1, ")": -1}.get(words[j], 0)
                if depth < 0 or depth == 0 and words[j] in ("ORDER", "LIMIT", "UNION"):
                    break
                if kinds[j] == "word" and words[j] in names and at(j - 1) != "." and at(j + 1) not in ("(", "."):
                    raise UntranslatedSQL("HAVING with a column alias")
        elif w == "ORDER" and at(n + 1) == "BY":
            blank_order(n)
        elif w == "NULLS" and at(n + 1) in ("FIRST", "LAST"):
            raise UntranslatedSQL("NULLS FIRST / LAST (the adapter adds it)")
        elif w == "LIMIT" and at(n + 2) == ",":
            raise UntranslatedSQL("LIMIT with a comma")
    if ignore:
        if "CONFLICT" in words or "RETURNING" in words:
            raise UntranslatedSQL("INSERT OR IGNORE with ON CONFLICT or RETURNING")
        last = len(sig) - 1
        if words[last] == ";":
            last -= 1
        post[sig[last]] += " ON CONFLICT DO NOTHING"
    return "".join(a + b + c for a, b, c in zip(pre, out, post))
