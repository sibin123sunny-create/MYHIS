"""The facility a connection works for (stage E2, rules in IMPLEMENTATION_PLAN.md).

On PostgreSQL every connection starts blind: it sees no row of an owned table (`facility_map.py`) until `apply` or `whole_group` says
which facilities it may see. SQLite holds one facility and has no filter; a second one is refused there.
"""
from flask import has_request_context

from . import dbapi


def seed(db):
    """The group with its one facility, for a new database and at the upgrade: every existing row already belongs to facility 1."""
    if db.execute("SELECT 1 FROM facilities").fetchone():
        return
    seller = db.execute("SELECT seller_name, seller_name_ar, vat_number, cr_number FROM einvoice_settings").fetchone()
    name = (seller and seller["seller_name"]) or "Hospital"
    ar = seller["seller_name_ar"] if seller else None
    gid = db.execute("INSERT INTO org_groups (name, name_ar) VALUES (?, ?)", (name, ar)).lastrowid
    eid = db.execute("INSERT INTO legal_entities (group_id, name, name_ar, cr_number, vat_number) VALUES (?, ?, ?, ?, ?)",
                     (gid, name, ar, seller["cr_number"] if seller else None, seller["vat_number"] if seller else None)).lastrowid
    db.execute("INSERT INTO facilities (id, legal_entity_id, code, name, name_ar) VALUES (1, ?, 'H1', ?, ?)", (eid, name, ar))


def all_ids(db, closed=True):
    """`closed`: with the facilities that are no longer active. A backup without them would lose their records."""
    try:
        return [r[0] for r in db.execute(f"SELECT id FROM facilities {'' if closed else 'WHERE active = 1'} ORDER BY id")]
    except dbapi.OperationalError:  # the very first start: the tables are about to be made
        return []


def apply(db):
    """For a new connection of the application. In a request: the working facility. Commands and jobs: the whole group."""
    if db.engine != "postgresql":
        return
    if not has_request_context():
        return whole_group(db)
    ids = all_ids(db, closed=False)
    if len(ids) == 1:
        db.see(ids[0], ids)
    # several facilities: chosen at sign-in (E2-2); until then the connection stays blind


def whole_group(db):
    """Read and change rows of all facilities (rule 6). A new row needs its facility named unless there is only one."""
    if db.engine == "postgresql":
        ids = all_ids(db)
        db.see(ids[0] if len(ids) == 1 else None, ids)
