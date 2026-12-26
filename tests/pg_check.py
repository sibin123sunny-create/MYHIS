"""The PostgreSQL test server (phases 57d-2 / 57d-3): the HIS tables in a schema of its own, removed afterwards. Used only when
HMS_TEST_DATABASE_URL is set, for example postgresql://hms_test_user@localhost:5433/hms_test (password in pgpass.conf).
Setup: postgresql-test/README.md."""
import os
import re
import uuid

from hms import dbapi, pg


def url():
    return os.environ.get("HMS_TEST_DATABASE_URL", "").strip()


class Server:
    def __init__(self, tables=True):
        import psycopg  # only needed with a server
        self.error = psycopg.Error
        self.integrity_error = psycopg.IntegrityError
        self.db = psycopg.connect(url(), autocommit=True, connect_timeout=10)
        if not self.db.info.dbname.endswith("_test"):
            self.db.close()
            raise RuntimeError("HMS_TEST_DATABASE_URL must name a database whose name ends in _test")
        self.schema = f"check_{uuid.uuid4().hex[:12]}"  # each server its own: two can be open in one run
        self._drop()
        self.db.execute(f"CREATE SCHEMA {self.schema}")
        self.db.execute(f"SET search_path = {self.schema}, public")
        self.db.execute("SET hms.time_zone = 'Asia/Riyadh'")
        self.db.execute("SET hms.facility = '1'")
        self.db.execute("SET hms.facilities = '{1}'")  # what the application does for one facility (E2)
        try:
            if tables:
                pg.upgrade(self.db, any_locale=True)
        except BaseException:
            self.close()
            raise

    def refuses(self, sql):
        """What PostgreSQL has against the statement (written for SQLite), or None. It reads the statement and runs nothing."""
        count = [0]

        def number(m):
            if m.group() == "%%":
                return "%"
            count[0] += 1
            return f"${count[0]}"
        answer = self.db.pgconn.prepare(b"", re.sub(r"%%|%s", number, dbapi.to_postgres(sql)).encode())
        return None if answer.status == 1 else answer.error_message.decode(errors="replace").splitlines()[0]

    def _drop(self):
        """In small steps: dropping some 500 tables at once needs more locks than the server's default allows."""
        names = [r[0] for r in self.db.execute("SELECT tablename FROM pg_tables WHERE schemaname = %s", (self.schema,))]
        for i in range(0, len(names), 25):
            self.db.execute("DROP TABLE " + ", ".join(f'{self.schema}."{n}"' for n in names[i:i + 25]) + " CASCADE")
        self.db.execute(f"DROP SCHEMA IF EXISTS {self.schema} CASCADE")

    def close(self):
        self._drop()
        self.db.close()
