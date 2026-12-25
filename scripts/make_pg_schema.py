"""Writes hms/pg/schema.json, the PostgreSQL structure, from a freshly migrated throwaway SQLite database (phase 57d-2).
Run it after every change of the schema: .venv/Scripts/python scripts/make_pg_schema.py"""
import hashlib
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from hms import dbapi  # noqa: E402
from hms.facility_map import PER_FACILITY, owned  # noqa: E402

TYPES = {"TEXT": "text", "INTEGER": "bigint", "REAL": "double precision"}
# case-blind lookups by lower(column) (dbapi): SQLite needs no index of its own for them
MORE_INDEXES = {"ix_patients_mrn_lower": 'CREATE INDEX "ix_patients_mrn_lower" ON "patients" (lower(mrn))',
                "ix_lab_samples_sample_no_lower": 'CREATE INDEX "ix_lab_samples_sample_no_lower" ON "lab_samples" (lower(sample_no))'}
# lists of one day or a period (`date(column)`) in the tables that grow every day (57d-4c rule 21)
DAYS = {"encounters": "encounter_at", "bills": "bill_at", "payments": "paid_at", "diag_results": "authorised_at",
        "lab_samples": "collected_at", "stock_moves": "at", "service_orders": "ordered_at", "audit_log": "at"}
MORE_INDEXES |= {f"ix_{t}_when": f'CREATE INDEX "ix_{t}_when" ON "{t}" ({"facility_id, " if owned(t) else ""}{c})' for t, c in DAYS.items()}
# short lists of what is open among a year of finished rows
MORE_INDEXES |= {"ix_service_orders_work": 'CREATE INDEX "ix_service_orders_work" ON "service_orders" (work_status, status)',
                 "ix_encounters_type": 'CREATE INDEX "ix_encounters_type" ON "encounters" (encounter_type, status)'}
STARTS = {"PRIMARY", "NOT", "NULL", "UNIQUE", "DEFAULT", "CHECK", "REFERENCES", "COLLATE", "GENERATED"}


def tokens(sql):
    """The words, texts and signs of a definition, without spaces and comments."""
    out, at = [], 0
    while at < len(sql):
        m = dbapi._TOKEN.match(sql, at)
        if not m:
            raise ValueError(f"Can't read: {sql[at:at + 40]!r}")
        at = m.end()
        if m.lastgroup not in ("space", "comment"):
            out.append(m.group())
    return out


def bracket(ts, i):
    """ts[i] is '(': the tokens inside, and the position after the closing one."""
    if ts[i] != "(":
        raise ValueError(f"( expected, not {ts[i]} in {' '.join(ts)[:200]}")
    depth = 0
    for j in range(i, len(ts)):
        depth += {"(": 1, ")": -1}.get(ts[j], 0)
        if depth == 0:
            return ts[i + 1:j], j + 1
    raise ValueError("Bracket not closed")


def split(ts):
    parts, depth = [[]], 0
    for t in ts:
        depth += {"(": 1, ")": -1}.get(t, 0)
        if t == "," and depth == 0:
            parts.append([])
        else:
            parts[-1].append(t)
    return parts


def text(ts):
    out = ""
    for t in ts:
        glue = not out or t in (")", ",", ".") or out[-1] in "(." or (t == "(" and (out[-1].isalnum() or out[-1] == "_")
                                                                     and out.split()[-1].upper() not in {"IN", "AND", "OR", "NOT"})
        out += t if glue else " " + t
    return out


def expression(ts):
    pg = dbapi.to_postgres("SELECT " + text(ts))
    if not pg.startswith("SELECT ") or "%s" in pg:
        raise ValueError(f"Unexpected expression: {text(ts)}")
    return pg[7:].replace("%%", "%")


def short(name):
    """PostgreSQL cuts names at 63 bytes, silently; two could become one."""
    return name if len(name) <= 63 else f"{name[:54]}_{hashlib.sha256(name.encode()).hexdigest()[:8]}"


def table(name, sql):
    ts = tokens(sql)
    body, end = bracket(ts, ts.index("("))
    if end != len(ts):
        raise ValueError(f"{name}: unexpected {ts[end:]}")
    columns, constraints, primary = {}, {}, []

    def add(kind, cols, ddl):
        key = short(f"{kind}_{name}_{cols}")
        if key in constraints:
            raise ValueError(f"{name}: {key} twice")
        constraints[key] = ddl

    def check(ts):
        expr = expression(ts)
        key = f"ck_{name[:45]}_{hashlib.sha256(expr.encode()).hexdigest()[:8]}"
        constraints[key] = f"CHECK ({expr})"

    def references(ts, i, cols):
        target, i = ts[i + 1], i + 2
        ddl = f'FOREIGN KEY ({", ".join(cols)}) REFERENCES "{target}"'
        if i < len(ts) and ts[i] == "(":
            to, i = bracket(ts, i)
            ddl += f" ({text(to)})"
        while i < len(ts) and ts[i].upper() == "ON":
            words = 3 if ts[i + 2].upper() in ("CASCADE", "RESTRICT") else 4
            ddl += " " + " ".join(ts[i:i + words]).upper()
            i += words
        add("fk", "_".join(cols), ddl)
        return i

    for part in split(body):
        first = part[0].upper()
        if first in ("PRIMARY", "UNIQUE", "CHECK", "FOREIGN"):
            inner, end = bracket(part, 1 if first in ("UNIQUE", "CHECK") else 2)
            if first == "FOREIGN":
                end = references(part, end, inner[::2])
            elif first == "CHECK":
                check(inner)
            elif first == "PRIMARY":
                primary = inner[::2]
            else:
                add("uq", "_".join(inner[::2]), f"UNIQUE ({text(inner)})")
            if end != len(part):
                raise ValueError(f"{name}: unexpected {part[end:]}")
            continue
        column = part[0].strip('"')
        c = columns[column] = {"type": TYPES[part[1].upper()]}
        i = 2
        while i < len(part):
            word = part[i].upper()
            if word == "PRIMARY":
                primary, i = [column], i + 2
                if i < len(part) and part[i].upper() == "AUTOINCREMENT":
                    c["identity"], i = True, i + 1
            elif word == "NOT":
                c["required"], i = True, i + 2
            elif word == "NULL":
                i += 1
            elif word == "UNIQUE":
                add("uq", column, f"UNIQUE ({column})")
                i += 1
            elif word == "COLLATE" and part[i + 1].upper() == "NOCASE":
                c["type"], i = "citext", i + 2
            elif word == "DEFAULT":
                if part[i + 1] == "(":
                    inner, i = bracket(part, i + 1)
                    c["default"] = expression(inner)
                else:
                    size = 2 if part[i + 1] in "+-" else 1
                    c["default"], i = "".join(part[i + 1:i + 1 + size]), i + 1 + size
            elif word == "CHECK":
                inner, i = bracket(part, i + 1)
                check(inner)
            elif word == "REFERENCES":
                i = references(part, i, [column])
            elif word == "GENERATED":
                inner, i = bracket(part, i + 3)
                c["generated"], i = expression(inner), i + 1  # STORED / VIRTUAL
            else:
                raise ValueError(f"{name}.{column}: unexpected {part[i:]}")
    if primary:
        for p in primary:
            columns[p]["required"] = True
        constraints[short(f"pk_{name}")] = f"PRIMARY KEY ({', '.join(primary)})"
    return {"columns": columns, "constraints": constraints}


def facility(name, t):
    """E2-1: whose row it is comes from the connection, and names, codes and settings are unique per facility."""
    if "facility_id" in t["columns"]:
        t["columns"]["facility_id"]["default"] = "here()"
    if name in PER_FACILITY:
        old = f"({PER_FACILITY[name]})"
        key, ddl = next((k, d) for k, d in t["constraints"].items() if d in (f"UNIQUE {old}", f"PRIMARY KEY {old}"))
        t["constraints"] = {(short(f"{k}_per_facility") if k == key else k): (ddl.replace("(", "(facility_id, ") if k == key else d)
                            for k, d in t["constraints"].items()}
    return t


def index(name, on, sql):
    ts = tokens(sql)
    at = ts.index("(")
    cols, end = bracket(ts, at)
    out = []
    for c in split(cols):
        blind = [x.upper() for x in c[-2:]] == ["COLLATE", "NOCASE"]
        out.append(f"lower({text(c[:-2])})" if blind else text(c))
    where = ""
    if end < len(ts):
        if ts[end].upper() != "WHERE":
            raise ValueError(f"{name}: unexpected {ts[end:]}")
        where = f" WHERE {expression(ts[end + 1:])}"
    unique = "UNIQUE " if ts[1].upper() == "UNIQUE" else ""
    return f'CREATE {unique}INDEX "{short(name)}" ON "{on}" ({", ".join(out)}){where}'


def structure(sqlite_file):
    db = sqlite3.connect(Path(sqlite_file).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        rows = db.execute("""SELECT type, name, tbl_name, sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'
                             ORDER BY name""").fetchall()
    finally:
        db.close()
    out = {"tables": {n: facility(n, table(n, sql)) for kind, n, _on, sql in rows if kind == "table"},
           "indexes": {short(n): index(n, on, sql) for kind, n, on, sql in rows if kind == "index"} | MORE_INDEXES}
    names = [n for t in out["tables"].values() for n in t["constraints"] if not n.startswith(("fk_", "ck_"))] + list(out["indexes"])
    twice = {n for n in names if names.count(n) > 1} | {n for n in names if n in out["tables"]}
    if twice or any(len(n) > 63 for n in [*out["tables"], *names]):
        raise ValueError(f"Names too long or used twice: {sorted(twice)}")
    if {r[0] for r in rows} - {"table", "index", "trigger"}:
        raise ValueError("Views are not handled")
    return out


def write_text(found):
    return json.dumps(found, indent=1, ensure_ascii=False, sort_keys=False) + "\n"


def main():
    from hms import create_app
    from hms.db import init_db
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        d = Path(tmp)
        app = create_app({"TESTING": True, "DATABASE": str(d / "s.sqlite"), "SECRET_KEY": "throwaway", "UPLOAD_DIR": str(d / "up"),
                          "DOWNTIME_DIR": str(d / "dt"), "DR_DIR": str(d / "dr"), "DR_STORE": str(d / "drs"),
                          "DR_MARKER": str(d / "m.json"), "BACKUP_FOLDERS": [], "HL7_CHANNELS": []})
        with app.app_context():
            init_db(admin_password="throwaway-pass-123")
        found = structure(d / "s.sqlite")
    (ROOT / "hms/pg/schema.json").write_text(write_text(found), encoding="utf-8", newline="\n")
    print(f"{len(found['tables'])} tables, {sum(len(t['constraints']) for t in found['tables'].values())} constraints, "
          f"{len(found['indexes'])} indexes written to hms/pg/schema.json")


if __name__ == "__main__":
    main()
