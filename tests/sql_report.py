"""`pytest --sql-report`: the work list for phase 57d-3. Records the SQL texts the application runs (never the values
given with them) and where each comes from, then tries to translate each to PostgreSQL."""
import math
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, localcontext

from hms import dbapi

APP = os.path.dirname(os.path.abspath(dbapi.__file__))


def start():
    seen = {}

    def note(sql):
        f = sys._getframe(2)
        path = os.path.abspath(f.f_code.co_filename)
        if path.startswith(APP) and path != os.path.abspath(dbapi.__file__):  # not the tests' own statements
            seen.setdefault(sql, f"{os.path.relpath(path, os.path.dirname(APP))}:{f.f_lineno}".replace(os.sep, "/"))

    class Recording(dbapi.connection_class):  # also on top of run_translated()
        def execute(self, sql, *args):
            note(sql)
            return super().execute(sql, *args)

        def executemany(self, sql, *args):
            note(sql)
            return super().executemany(sql, *args)

    dbapi.connection_class = Recording
    return seen


def write(path, seen, server=None):
    problems, fine, asked = defaultdict(list), 0, defaultdict(list)
    for sql, where in seen.items():
        try:
            dbapi.to_postgres(sql)
            fine += 1
            if server and not where.startswith("hms/db.py:"):
                answer = server.refuses(sql)
                if answer:
                    asked["PostgreSQL: " + answer].append((where, " ".join(sql.split())))
        except dbapi.UntranslatedSQL as e:
            # upgrades of old SQLite files never run on PostgreSQL
            what = "SQLite upgrade code in db.py (57d-2)" if where.startswith("hms/db.py:") else str(e)
            problems[what].append((where, " ".join(sql.split())))
    later = sum(len(rows) for what, rows in problems.items() if "57d-2" in what or what in ("PRAGMA", "sqlite_master"))
    head = (f"SQL report: {len(seen)} statements, {fine} translated, {later} for 57d-2, "
            f"{len(seen) - fine - later} to rewrite in 57d-3")
    if server:
        head += f", {sum(map(len, asked.values()))} refused by the PostgreSQL server"
        problems.update(asked)
    with open(path, "w", encoding="utf-8") as f:
        f.write(head + "\n\n")
        for what, rows in sorted(problems.items(), key=lambda x: -len(x[1])):
            f.write(f"{len(rows):5}  {what}\n")
        for what, rows in sorted(problems.items(), key=lambda x: -len(x[1])):
            f.write(f"\n== {what} ({len(rows)})\n")
            f.writelines(f"{where}  {sql}\n" for where, sql in sorted(rows))
    return head


# ---------------- the PostgreSQL functions, as they must behave (57d-2 writes them in PostgreSQL) ----------------

def _read(text):
    """The moment in a stored text, or None: what SQLite reads of the forms the HIS stores."""
    m = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)(?:[ T](\d\d):(\d\d)(?::(\d\d)(?:\.\d+)?)?)?", str(text) if text is not None else "")
    if not m:
        return None
    y, mo, d, h, mi, s = (int(x or 0) for x in m.groups())
    if not (1 <= mo <= 12 and 1 <= d <= 31 and h < 24 and mi < 60 and s < 60):
        return None
    return datetime(y, mo, 1, h, mi, s) + timedelta(days=d - 1)  # 30 February is 2 March, as in SQLite


def _write(t):
    return t.strftime("%Y-%m-%d %H:%M:%S") if t else None


def time_of(text):
    return _write(_read(text))


def day_of(text):
    return (time_of(text) or "")[:10] or None


def time_shift(text, shift):
    t = _read(text)
    m = re.fullmatch(r"([+-]?\d+(?:\.\d+)?) (second|minute|hour|day|month|year)s?", shift or "", re.I)
    if t is None or m is None:
        return None
    n, unit = float(m.group(1)), m.group(2).lower()
    if unit in ("month", "year"):
        months = int(text[:4]) * 12 + int(text[5:7]) - 1 + int(n) * (12 if unit == "year" else 1)
        first = t.replace(year=months // 12, month=months % 12 + 1, day=1)
        return _write(first + timedelta(days=int(text[8:10]) - 1))  # 31 January + 1 month = 3 March, as in SQLite
    return _write(t + timedelta(**{unit + "s": n}))


def julian_day(text):
    t = _read(text)
    return None if t is None else (t - datetime(2000, 1, 1)).total_seconds() / 86400 + 2451544.5


def ilike(pattern, text):
    """`text ILIKE pattern ESCAPE ''` as PostgreSQL does it: text only, letter case of every alphabet ignored."""
    if text is None or pattern is None:
        return None
    if not isinstance(text, str) or not isinstance(pattern, str):
        raise TypeError("ILIKE needs text")
    rule = "".join(".*" if c == "%" else "." if c == "_" else re.escape(c) for c in pattern.lower())
    return int(re.fullmatch(rule, text.lower(), re.S) is not None)


def lower(text):
    """PostgreSQL's lower(): text only, every alphabet (SQLite's own changes A–Z only and takes numbers)."""
    if text is not None and not isinstance(text, str):
        raise TypeError("lower() needs text")
    return None if text is None else text.lower()


def round_to(x, n):
    """SQLite's round(): the exact value of the stored number, half away from zero. Not round(CAST(x AS numeric), n), which cuts
    x to 15 digits first: 3627.225 is stored a little below and gives 3627.22, not .23. In PostgreSQL: from float8send(x)."""
    if x is None:
        return None
    if isinstance(x, str):
        raise TypeError("round_to() needs a number")
    with localcontext() as c:
        c.prec = 400
        return float(Decimal(x).quantize(Decimal(1).scaleb(-n), ROUND_HALF_UP))


def _pick(best):
    def f(*values):
        if None in values:  # SQLite answers NULL, PostgreSQL leaves the NULL out: neither is wanted
            raise ValueError("GREATEST / LEAST with NULL")
        return best(values)  # a TypeError for text beside a number, as PostgreSQL
    return f


class StringAgg:
    def __init__(self):
        self.parts = []

    def step(self, text, separator):
        if text is not None:
            if not isinstance(text, str):
                raise TypeError("string_agg() needs text")
            self.parts += [separator, text] if self.parts else [text]

    def finalize(self):
        return "".join(self.parts) if self.parts else None


def add_functions(db):
    db.create_function("round_to", 2, round_to, deterministic=True)
    db.create_function("greatest", -1, _pick(max), deterministic=True)
    db.create_function("least", -1, _pick(min), deterministic=True)
    db.create_aggregate("string_agg", 2, StringAgg)
    db.create_function("lower", 1, lower, deterministic=True)
    db.create_function("like", 2, ilike, deterministic=True)  # SQLite calls it for its LIKE operator
    now = lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db.create_function("now_local", 0, now)
    db.create_function("today_local", 0, lambda: now()[:10])
    db.create_function("trunc", 1, lambda x: None if x is None else math.trunc(x))
    for f, n in ((time_of, 1), (day_of, 1), (time_shift, 2), (julian_day, 1)):
        db.create_function(f.__name__, n, f, deterministic=True)


def back(sql):
    """The PostgreSQL text in a form SQLite runs: its placeholders, and INSERT OR IGNORE (SQLite can't parse
    ON CONFLICT after INSERT … SELECT without WHERE)."""
    pg = dbapi.to_postgres(sql)
    if pg.count(" ON CONFLICT DO NOTHING") > sql.count(" ON CONFLICT DO NOTHING"):
        pg = re.sub(r"(?i)\b(insert)\s+into\b", r"\1 OR IGNORE INTO", pg.replace(" ON CONFLICT DO NOTHING", "", 1), count=1)
    pg = re.sub(r"\bILIKE\b(.*?) ESCAPE ''", r"LIKE\1", pg, flags=re.S)  # answered by ilike() above
    pg = re.sub(r"string_agg\(DISTINCT ([\w.]+), ','\)", r"group_concat(DISTINCT \1)", pg)  # SQLite: DISTINCT takes one value
    return re.sub(r"%%|%s", lambda m: "%" if m.group() == "%%" else "?", pg)


def run_translated():
    class Translated(dbapi.Connection):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            add_functions(self)

        def _sql(self, sql):
            try:
                return back(sql)
            except dbapi.UntranslatedSQL:
                return sql

        def execute(self, sql, *args):
            return super().execute(self._sql(sql), *args)

        def executemany(self, sql, *args):
            return super().executemany(self._sql(sql), *args)

    dbapi.connection_class = Translated


# amounts and the decimals they are rounded to: the PostgreSQL round_to() must answer like SQLite here too
ROUND_CASES = [(x, n) for x in (1.005, 2.675, 3627.225, -300.005, -299.95, 441.45, 58.535, 27869.995, 4015.95, 0.125, 0.5, 1.5, -0.5, 2.5,
                                1e9 + 0.125, 1e13 + 0.25, 1e-9, 0.0, 7, None) for n in (0, 1, 2)]

# (text, shift or None): every form the HIS stores and shifts by; the PostgreSQL functions must answer like SQLite
DATE_CASES = [(t, s) for t in ("2026-12-23", "2026-12-23 10:15", "2026-12-23T10:15", "2026-12-23 10:15:59", "2026-01-31 23:50:00",
                               "2028-02-29", "2026-02-30", "2026-12-31 23:59:59", "", None, "x", "2026-13-01", "10/12/2026")
              for s in (None, "+1 day", "-1 day", "+30 days", "-365 days", "+1 month", "-12 months", "-1 year", "-30 minutes",
                        "+90 minutes", "-8 hours", "+72 hours", "15 seconds", "+1.5 days", "nonsense")]
