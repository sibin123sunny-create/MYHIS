"""The one door to the database (phase 57d-1a, rules in IMPLEMENTATION_PLAN.md).

Only this file imports `sqlite3`. The SQL in the application stays as written, with `?` placeholders; `connect()` returns
a normal SQLite connection with two additions, `begin_write()` and `savepoint()`. PostgreSQL comes with 57d-1b:
`to_postgres()` already translates the SQL that has an exact equivalent and refuses the rest by name.

`db.in_transaction` means "this connection holds an open write": False after a SELECT, True after an INSERT, False after
commit and rollback. The audit trail relies on it (security.chain_insert / log_view).
"""
import re
import sqlite3
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

Error = sqlite3.Error
IntegrityError = sqlite3.IntegrityError
OperationalError = sqlite3.OperationalError
Row = sqlite3.Row

BUSY_SECONDS = 10          # wait for another writer instead of failing with "database is locked"
MIN_SQLITE = (3, 39, 0)    # IS [NOT] DISTINCT FROM


# ---------------------------------------------------------------- which engine

def check_engine(url, version=None):
    """'sqlite', or RuntimeError with a message that is safe to print: the URL holds a password, so no part of it is
    repeated (a badly written URL can carry the password in any of its parts)."""
    url = (url or "").strip()
    if url:
        if re.match(r"postgres(ql)?://", url, re.I):
            raise RuntimeError("HMS_DATABASE_URL names a PostgreSQL database, which is not available yet (phase 57d-1b). "
                               "Remove HMS_DATABASE_URL to use SQLite.")
        raise RuntimeError("HMS_DATABASE_URL is not recognised. Remove it to use SQLite.")
    if (version or sqlite3.sqlite_version_info) < MIN_SQLITE:
        raise RuntimeError(f"SQLite {'.'.join(map(str, MIN_SQLITE))} or later is required "
                           f"(this Python has {sqlite3.sqlite_version}).")
    return "sqlite"


# ---------------------------------------------------------------- connections

class Connection(sqlite3.Connection):
    _savepoints = 0

    def begin_write(self):
        """Take the write lock now, before the first read (views read then write: document numbers, stock, the audit
        chain). Fails when a transaction is already open."""
        self.execute("BEGIN IMMEDIATE")

    @contextmanager
    def savepoint(self):
        """Undo only this block when it fails, then pass the error on: put `try / except` around the `with`, never
        inside it. Without an open transaction one is started and left open for the caller to commit (rolled back when
        the block fails). The block must not commit."""
        own = not self.in_transaction
        if own:
            self.begin_write()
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
            raise
        self.execute(f"RELEASE {name}")


connection_class = Connection  # the SQL report of the tests replaces it (tests/sql_report.py)


def connect(path):
    """The live database."""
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


def table_exists(db, table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (_name(table),)).fetchone() is not None


def columns(db, table):
    """{column: declared type} in table order; empty when the table doesn't exist."""
    return {r[1]: r[2] for r in db.execute(f"PRAGMA table_info({_name(table)})")}


def integrity_problem(db):
    """None, or what the engine's own check found."""
    found = db.execute("PRAGMA integrity_check").fetchone()[0]
    return None if found == "ok" else found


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

_FUNCTIONS = {"STRFTIME", "JULIANDAY", "UNIXEPOCH", "TIME", "GROUP_CONCAT", "IFNULL", "INSTR", "PRINTF", "TYPEOF", "TOTAL",
              "LAST_INSERT_ROWID", "CHAR", "HEX", "QUOTE", "ZEROBLOB", "IIF", "UNICODE", "CHANGES"}
_WORDS = {"LIKE": "LIKE (letter case)", "GLOB": "GLOB", "COLLATE": "COLLATE", "PRAGMA": "PRAGMA", "SQLITE_MASTER": "sqlite_master",
          "ROWID": "rowid", "REGEXP": "REGEXP", "INDEXED": "INDEXED BY", "ATTACH": "ATTACH"}
_COMPARE = {"=", "<>", "!=", "<", ">", "<=", ">=", "IS", "IN", "AND", "OR", "NOT", "BETWEEN", "LIKE"}


def _tokens(sql):
    out, pos = [], 0
    while pos < len(sql):
        m = _TOKEN.match(sql, pos)
        if m is None:
            raise UntranslatedSQL(f"unknown character or open quote: {sql[pos]!r}")
        out.append((m.lastgroup, m.group()))
        pos = m.end()
    return out


@lru_cache(maxsize=8192)
def to_postgres(sql):
    """The same statement for PostgreSQL (psycopg placeholders). Raises UntranslatedSQL for a construct it knows it
    can't translate. It can't see everything: the order of NULLs in ORDER BY, a loose GROUP BY and a whole number used
    as a condition need PostgreSQL itself (57d-3)."""
    toks = _tokens(sql)
    sig = [i for i, (kind, _t) in enumerate(toks) if kind not in ("space", "comment")]  # what counts
    words = [toks[i][1].upper() if toks[i][0] == "word" else toks[i][1] for i in sig]
    kinds = [toks[i][0] for i in sig]
    out = [t.replace("%", "%%") for _k, t in toks]
    ignore = False

    def at(n):
        return words[n] if 0 <= n < len(words) else ""

    def arguments(n):
        """For the '(' at n: (closing index, commas at its own level, words at its own level)."""
        depth, commas, own = 0, 0, []
        for j in range(n, len(words)):
            if kinds[j] == "op" and words[j] == "(":
                depth += 1
            elif kinds[j] == "op" and words[j] == ")":
                depth -= 1
                if depth == 0:
                    return j, commas, own
            elif depth == 1:
                own.append(words[j])
                commas += kinds[j] == "op" and words[j] == ","
        raise UntranslatedSQL("a bracket is not closed")

    def replace(first, last, text):
        for i in range(sig[first], sig[last] + 1):
            out[i] = ""
        out[sig[first]] = text

    if at(0) in ("CREATE", "ALTER", "DROP"):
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
        if call and (w in _FUNCTIONS or w.startswith("JSON_")):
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
        elif w == "AS" and at(n + 1) == "REAL":
            raise UntranslatedSQL("CAST AS REAL (half the precision)")
        elif call and w in ("DATE", "DATETIME"):
            close, _commas, _own = arguments(n + 1)
            if words[n + 2:close] != ["'now'", ",", "'localtime'"]:
                raise UntranslatedSQL(w.lower() + "() with other arguments")
            replace(n, close, "now_local()" if w == "DATETIME" else "today_local()")
        elif call and w in ("MAX", "MIN", "ROUND"):
            if arguments(n + 1)[1]:
                raise UntranslatedSQL(w.lower() + "() with two values")
        elif call and w == "SUM":
            own = arguments(n + 1)[2]
            if "CASE" not in own and _COMPARE & set(own):
                raise UntranslatedSQL("sum() of a comparison")
        elif w == "LIMIT" and at(n + 2) == ",":
            raise UntranslatedSQL("LIMIT with a comma")
    if ignore:
        if "CONFLICT" in words or "RETURNING" in words:
            raise UntranslatedSQL("INSERT OR IGNORE with ON CONFLICT or RETURNING")
        last = len(sig) - 1
        if words[last] == ";":
            last -= 1
        out[sig[last]] += " ON CONFLICT DO NOTHING"
    return "".join(out)
