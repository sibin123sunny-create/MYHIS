"""`pytest --sql-report`: the work list for phase 57d-3. Records the SQL texts the application runs (never the values
given with them) and where each comes from, then tries to translate each to PostgreSQL."""
import os
import sys
from collections import defaultdict

from hms import dbapi

APP = os.path.dirname(os.path.abspath(dbapi.__file__))


def start():
    seen = {}

    def note(sql):
        f = sys._getframe(2)
        path = os.path.abspath(f.f_code.co_filename)
        if path.startswith(APP) and path != os.path.abspath(dbapi.__file__):  # not the tests' own statements
            seen.setdefault(sql, f"{os.path.relpath(path, os.path.dirname(APP))}:{f.f_lineno}".replace(os.sep, "/"))

    class Recording(dbapi.Connection):
        def execute(self, sql, *args):
            note(sql)
            return super().execute(sql, *args)

        def executemany(self, sql, *args):
            note(sql)
            return super().executemany(sql, *args)

    dbapi.connection_class = Recording
    return seen


def write(path, seen):
    problems, fine = defaultdict(list), 0
    for sql, where in seen.items():
        try:
            dbapi.to_postgres(sql)
            fine += 1
        except dbapi.UntranslatedSQL as e:
            problems[str(e)].append((where, " ".join(sql.split())))
    head = f"SQL report: {len(seen)} statements, {fine} translated, {len(seen) - fine} to rewrite in 57d-3"
    with open(path, "w", encoding="utf-8") as f:
        f.write(head + "\n\n")
        for what, rows in sorted(problems.items(), key=lambda x: -len(x[1])):
            f.write(f"{len(rows):5}  {what}\n")
        for what, rows in sorted(problems.items(), key=lambda x: -len(x[1])):
            f.write(f"\n== {what} ({len(rows)})\n")
            f.writelines(f"{where}  {sql}\n" for where, sql in sorted(rows))
    return head
