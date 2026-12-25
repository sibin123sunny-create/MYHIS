"""Speed of the HIS on PostgreSQL (phase 57d-4c, rule 22): one made-up hospital year on the local test server.

    .venv/Scripts/python postgresql-test/scripts/speed.py data [--facilities 2]      make the database hms_speed_test (once); each facility gets the full year
    .venv/Scripts/python postgresql-test/scripts/speed.py pages                      each common screen alone, 5 times
    .venv/Scripts/python postgresql-test/scripts/speed.py users 1 10 50 100 [--alone] [--think 5] [--processes 4] [--seconds 40]

With several facilities the pages are measured at the first one and the users are spread over all of them.
`--alone`: every save alone, as before 57d-4b. Needs local_server.py start. Only made-up data."""
import argparse
import http.client
import os
import re
import secrets
import statistics
import subprocess
import sys
import threading
import time
import urllib.parse
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
NAME, PORT, ADMIN = "hms_speed_test", 5433, "hms_local_admin"
URL = f"postgresql://hms_test_user@localhost:{PORT}/{NAME}"
WORK = ROOT / ".pytest_cache" / "speed"
PASSWORD = WORK / "password.txt"  # of the made-up users, for this database only
USERS = 100

SIZE = {"patients": 60_000, "encounters": 200_000, "orders": 300_000, "medications": 250_000, "vitals": 150_000, "audit": 1_500_000}
# visits spread over the last 365 days, about 550 of them today; 60 % seen by hour
FILL = """
INSERT INTO doctors (full_name, department_id, slot_minutes, work_start, work_end, consultation_fee)
  SELECT 'Dr. Made Up ' || n, (SELECT min(id) FROM departments), 5, '00:00', '23:55', 200 FROM generate_series(1, 57) n;
INSERT INTO doctor_fees (doctor_id, encounter_type_id, fee)
  SELECT d.id, t.encounter_type_id, 200 FROM doctors d, (SELECT DISTINCT encounter_type_id FROM doctor_fees) t
  WHERE d.full_name LIKE 'Dr. Made Up%';
INSERT INTO patients (mrn, full_name, first_name, last_name, date_of_birth, gender, phone, patient_status, created_at)
  SELECT (20000000 + n)::text, f || ' ' || l, f, l, to_char(date '1940-01-01' + (n * 7919 % 30000), 'YYYY-MM-DD'),
         CASE n % 2 WHEN 0 THEN 'Male' ELSE 'Female' END, '05' || lpad((n * 7907 % 100000000)::text, 8, '0'), 'Valid',
         to_char(localtimestamp - (365.0 * (1 - n / {patients}.0)) * interval '1 day', 'YYYY-MM-DD HH24:MI:SS')
  FROM (SELECT n, (ARRAY['Ahmed','Fatima','Omar','Sara','Khalid','Noura','Yousef','Huda','Ali','Mona'])[1 + n % 10] f,
               (ARRAY['Alharbi','Alqahtani','Alghamdi','Alotaibi','Alshehri','Alzahrani','Aldosari'])[1 + n % 7] || n l
        FROM generate_series(1, {patients}) n) x;
CREATE TEMP TABLE pt AS SELECT id, row_number() OVER (ORDER BY id) - 1 AS k FROM patients;
CREATE TEMP TABLE dr AS SELECT id, department_id, row_number() OVER (ORDER BY id) - 1 AS k FROM doctors;
CREATE TEMP TABLE sv AS SELECT s.*, c.name AS category, row_number() OVER (ORDER BY s.id) - 1 AS k FROM services s
  JOIN service_categories c ON c.id = s.category_id WHERE s.active = 1 AND c.section IS NOT NULL;
CREATE TEMP TABLE ty AS SELECT encounter_type_id AS id FROM doctor_fees LIMIT 1;
INSERT INTO encounters (encounter_no, encounter_type, encounter_type_id, patient_id, doctor_id, department_id, payer_type, status,
                        encounter_at, token_no, closed_at)
  SELECT 'OPX' || n, 'OP', (SELECT id FROM ty), pt.id, dr.id, dr.department_id, 'Self pay', CASE WHEN n > {encounters} - 550 THEN 'Open' ELSE 'Closed' END,
         a, 1000 + n % 500, CASE WHEN n > {encounters} - 550 THEN NULL ELSE a END
  FROM (SELECT n, to_char(date_trunc('day', localtimestamp) - (({encounters} - n) / 550) * interval '1 day' + (n * 7 % 1000) * interval '1 minute' * least(1, extract(hour from localtimestamp) / 17), 'YYYY-MM-DD HH24:MI:SS') a
        FROM generate_series(1, {encounters}) n) x
  JOIN pt ON pt.k = x.n * 7919 % (SELECT count(*) FROM pt) JOIN dr ON dr.k = x.n % (SELECT count(*) FROM dr) ORDER BY x.n;
CREATE TEMP TABLE en AS SELECT id, patient_id, doctor_id, encounter_at, row_number() OVER (ORDER BY id) - 1 AS k FROM encounters WHERE encounter_no LIKE 'OPX%';
CREATE INDEX ON en (k); ANALYZE en;
INSERT INTO appointments (patient_id, doctor_id, appt_date, appt_time, status)
  SELECT patient_id, doctor_id, substr(encounter_at, 1, 10), substr(encounter_at, 12, 5), 'Checked-in' FROM en WHERE k % 2 = 0
  ON CONFLICT DO NOTHING;
INSERT INTO bills (bill_no, patient_id, encounter_id, payer_type, gross, discount, net, paid, status, bill_at, bill_type)
  SELECT 'INVX' || k, patient_id, id, 'Self pay', 200, 0, 200, CASE WHEN k % 50 = 0 THEN 0 ELSE 200 END, CASE WHEN k % 50 = 0 THEN 'Unpaid' ELSE 'Paid' END,
         encounter_at, 'Consultation' FROM en;
INSERT INTO bill_items (bill_id, service, description, qty, rate, amount) SELECT id, 'consultation', 'Consultation', 1, 200, 200 FROM bills WHERE bill_no LIKE 'INVX%';
INSERT INTO payments (bill_id, amount, mode, paid_at, receipt_no) SELECT id, 200, 'Cash', bill_at, 'RCTX' || id FROM bills WHERE bill_no LIKE 'INVX%' AND paid > 0;
CREATE TEMP TABLE bi AS SELECT id, encounter_id FROM bills WHERE bill_no LIKE 'INVX%'; CREATE INDEX ON bi (encounter_id); ANALYZE bi;
INSERT INTO service_orders (order_no, encounter_id, patient_id, service_id, service_code, service_name, category_name, qty, rate, amount, ordered_at, status, bill_id, work_status)
  SELECT 'ORDX' || n, en.id, en.patient_id, sv.id, sv.code, sv.name, sv.category, 1, 80, 80, en.encounter_at, 'Ordered', bi.id,
         CASE WHEN n > {orders} - 600 THEN NULL ELSE 'Authorised' END
  FROM generate_series(1, {orders}) n JOIN en ON en.k = n * 2 / 3 % {encounters} JOIN sv ON sv.k = n % (SELECT count(*) FROM sv) JOIN bi ON bi.encounter_id = en.id;
INSERT INTO diag_results (order_id, section, status, authorised_at)
  SELECT o.id, c.section, 'Authorised', o.ordered_at FROM service_orders o JOIN services s ON s.id = o.service_id JOIN service_categories c ON c.id = s.category_id
  WHERE o.order_no LIKE 'ORDX%' AND o.work_status = 'Authorised';
INSERT INTO medications (patient_id, encounter_id, drug, dose, route, frequency, duration, created_at, status, dispense_status)
  SELECT en.patient_id, en.id, 'Medicine ' || n % 300, '1 tablet', 'Oral', 'BD (twice daily)', '5 days', en.encounter_at, 'Active',
         CASE WHEN n > {medications} - 500 THEN 'Pending' ELSE 'Dispensed' END
  FROM generate_series(1, {medications}) n JOIN en ON en.k = n * 4 / 5 % {encounters};
INSERT INTO vitals (patient_id, encounter_id, recorded_at, category_id) SELECT patient_id, id, encounter_at, (SELECT min(id) FROM vital_categories) FROM en WHERE k < {vitals};
INSERT INTO vital_values (vitals_id, param_id, value_num) SELECT v.id, p.id, 80 FROM vitals v, (SELECT id FROM vital_params ORDER BY id LIMIT 6) p;
INSERT INTO encounter_diagnoses (encounter_id, patient_id, code, description) SELECT id, patient_id, 'J06.9', 'Acute upper respiratory infection' FROM en;
INSERT INTO audit_log (user_id, action, entity, entity_id, prev_hash, hash, at) SELECT 1, 'view', 'patient', n, md5(n::text), md5((n + 1)::text), to_char(localtimestamp - ({audit} - n) * interval '20 seconds', 'YYYY-MM-DD HH24:MI:SS') FROM generate_series(1, {audit}) n;
"""


def app():
    os.environ["HMS_DATABASE_URL"] = URL
    from hms import create_app
    return create_app({"SECRET_KEY": "speed-test-only", "TAB_GUARD": False, "UPLOAD_DIR": str(WORK / "up"), "DOWNTIME_DIR": str(WORK / "dt"),
                       "DATABASE": str(WORK / "unused.sqlite"), "DR_DIR": str(WORK / "dr"), "DR_STORE": str(WORK / "drs"), "DR_MARKER": str(WORK / "m.json"),
                       "BACKUP_FOLDERS": [], "HL7_CHANNELS": [], "MULTI_FACILITY": True})


def at_facility(db, f):
    """A connection of this script works at one facility, like a request of the HIS (E2)."""
    db.execute("SELECT set_config('hms.facility', %s, false), set_config('hms.facilities', %s, false)", (str(f), "{%d}" % f))


SHARED = ("INSERT INTO doctors", "INSERT INTO doctor_fees", "INSERT INTO patients", "INSERT INTO audit_log")  # filled once for the group


def data(facilities=1):
    import psycopg
    WORK.mkdir(parents=True, exist_ok=True)
    with psycopg.connect(host="localhost", port=PORT, dbname="postgres", user=ADMIN, autocommit=True) as db:
        db.execute(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)")
        db.execute(f"CREATE DATABASE {NAME} OWNER hms_test_user")
    PASSWORD.write_text(secrets.token_urlsafe(16), encoding="ascii")
    os.environ["HMS_DATABASE_URL"] = URL
    from hms.db import get_db, init_db, seed_demo
    a = app()
    with a.app_context():
        init_db(admin_password=PASSWORD.read_text())
        seed_demo()
        db = get_db()
        hashed = db.execute("SELECT password_hash, modules FROM users WHERE username = 'admin'").fetchone()
        for n in range(USERS):
            db.execute("INSERT INTO users (username, full_name, role, password_hash, modules, user_type) VALUES (?, ?, 'admin', ?, ?, 'Normal User')",
                       (f"u{n}", f"User {n}", hashed[0], hashed[1]))
        db.commit()
    for f in range(2, facilities + 1):
        with a.test_request_context(), a.app_context():
            from hms import sites
            sites.add(get_db(), {"legal_entity_id": 1, "code": f"H{f}", "name": f"Hospital {f}"})
    with psycopg.connect(URL, autocommit=True) as db:
        places = [r[0] for r in db.execute("SELECT id FROM facilities ORDER BY id")]
    for f in places:
        with psycopg.connect(URL, autocommit=True) as db:
            db.execute("SELECT set_config('hms.time_zone', 'Asia/Riyadh', false)")
            at_facility(db, f)
            for statement in re.sub(r"'(OP|INV|ORD|RCT)X", rf"'\1X{f}-", FILL.format(**SIZE)).split(";\n"):
                if statement.strip() and (f == places[0] or not statement.strip().startswith(SHARED)):
                    t = time.time()
                    n = db.execute(statement).rowcount
                    print(f"{time.time() - t:6.1f} s {n:>9}  facility {f}: {' '.join(statement.split())[:70]}", flush=True)
    with psycopg.connect(URL, autocommit=True) as db:
        db.execute("VACUUM ANALYZE")


PAGES = ["/", "/patients/", "/patients/?q=Alharbi123", "/patients/?q=20031234", "/appointments/", "/encounters/", "/encounters/new?patient_id={p}", "/patients/{p}", "/billing/",
         "/billing/{b}", "/nursing/", "/nursing/encounter/{e}", "/emr/", "/emr/patient/{p}?eid={e}", "/pharmacy/", "/lab/collection", "/lab/results", "/lab/reports",
         "/lab/samples", "/er/", "/adt/", "/reports/revenue"]


def ids(db):
    e = db.execute("SELECT id, patient_id FROM encounters WHERE status = 'Open' ORDER BY id DESC LIMIT 1").fetchone()
    return {"e": e[0], "p": e[1], "b": db.execute("SELECT id FROM bills WHERE encounter_id = ? LIMIT 1", (e[0],)).fetchone()[0]}


def pages(slow=0.3):
    a = app()
    from hms.db import get_db
    from hms.pg import connection
    took, run = [], connection.Connection._run

    def timed(self, text, params=()):
        t = time.perf_counter()
        try:
            return run(self, text, params)
        finally:
            took.append((time.perf_counter() - t, text))
    connection.Connection._run = timed
    c = a.test_client()
    page = c.get("/login").get_data(as_text=True)
    c.post("/login", data={"_csrf": re.search(r'name="_csrf" value="([^"]+)"', page)[1], "username": "u0", "password": PASSWORD.read_text()})
    with a.app_context():
        db = get_db()
        first = db.execute("SELECT min(id) FROM facilities").fetchone()[0]
        db.see(first, [first])
        have = ids(db)
    for path in PAGES:
        times, took[:] = [], []
        for _ in range(5):
            t = time.perf_counter()
            r = c.get(path.format(**have))
            times.append(time.perf_counter() - t)
        print(f"{statistics.median(times) * 1000:7.0f} ms  {r.status_code}  {path}")
        for text, s in sorted({x: s for s, x in took}.items(), key=lambda x: -x[1])[:3] if statistics.median(times) > slow else ():
            print(f"            {s * 1000:6.0f} ms  {' '.join(text.split())[:230]}")


def serve(port, alone, threads=8):
    """One server process, like waitress: a fixed number of requests at a time, the rest wait."""
    from werkzeug.serving import WSGIRequestHandler, make_server
    a = app()
    if alone:
        for view in a.view_functions.values():
            if getattr(view, "parallel_save", False):
                view.parallel_save = False
    busy = threading.BoundedSemaphore(threads)

    def limited(environ, start):
        with busy:
            return list(a.wsgi_app(environ, start))

    class Quiet(WSGIRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_request(self, *x):
            pass
    print("ready", flush=True)
    make_server("127.0.0.1", port, limited, threaded=True, request_handler=Quiet).serve_forever()


class Browser:
    def __init__(self, port, n, facility=None):
        self.http, self.cookies = http.client.HTTPConnection("127.0.0.1", port, timeout=60), {}
        self.csrf = self.token("/login")
        r, _ = self.send("/login", {"username": f"u{n}", "password": PASSWORD.read_text()})
        assert r == 302, "sign-in failed"
        self.csrf = self.token("/encounters/new")
        self.facility = None
        if facility:
            r, page = self.send("/admin/facilities/work-at", {"facility": facility})
            assert r == 302, f"can't work at facility {facility}: {r}"
            self.facility = facility

    def token(self, path):
        _s, page = self.send(path)
        return re.search(r'name="_csrf" value="([^"]+)"', page)[1]

    def send(self, path, form=None):
        head = {"Cookie": "; ".join(f"{k}={v}" for k, v in self.cookies.items())}
        body = None
        if form is not None:
            body = urllib.parse.urlencode({"_csrf": getattr(self, "csrf", ""), **({"_facility": self.facility} if getattr(self, "facility", None) else {}), **form}, doseq=True)
            head["Content-Type"] = "application/x-www-form-urlencoded"
        self.http.request("POST" if body else "GET", path, body, head)
        r = self.http.getresponse()
        page = r.read().decode("utf-8", "replace")
        for h in r.headers.get_all("Set-Cookie") or ():
            k, v = h.split(";")[0].split("=", 1)
            self.cookies[k] = v
        return r.status, page


def users(count, args):
    import psycopg
    with psycopg.connect(URL) as db:
        places, open_visits, bills = [r[0] for r in db.execute("SELECT id FROM facilities ORDER BY id")], {}, {}
        for f in places:
            at_facility(db, f)
            open_visits[f] = [r[0] for r in db.execute("SELECT id FROM encounters WHERE status = 'Open' ORDER BY id")]
            bills[f] = [r[0] for r in db.execute("SELECT id FROM bills WHERE status = 'Unpaid' ORDER BY id")]
        db.execute("SELECT set_config('hms.facilities', %s, false)", ("{" + ",".join(map(str, places)) + "}",))
        free = [r[0] for r in db.execute("SELECT id FROM patients p WHERE mrn LIKE '2%%' AND NOT EXISTS (SELECT 1 FROM encounters e WHERE e.patient_id = p.id AND e.status = 'Open') ORDER BY random() LIMIT 20000")]
        doctors = [r[0] for r in db.execute("SELECT id FROM doctors ORDER BY id")]
        kind = db.execute("SELECT encounter_type_id FROM doctor_fees LIMIT 1").fetchone()[0]
    ports = [5601 + i for i in range(args.processes)]
    servers = [subprocess.Popen([sys.executable, __file__, "serve", str(p)] + (["--alone"] if args.alone else []), stdout=subprocess.PIPE, text=True) for p in ports]
    try:
        for s in servers:
            s.stdout.readline()
        time.sleep(1)
        seen, wrong, lock, stop = {"save": [], "page": []}, [], threading.Lock(), threading.Event()
        at = lambda n: places[n // len(ports) % len(places)]  # each server process gets users of every facility
        browsers = [Browser(ports[n % len(ports)], n, at(n) if len(places) > 1 else None) for n in range(count)]

        def work(n):
            b, turn, visits, unpaid = browsers[n], 0, open_visits[at(n)], bills[at(n)]
            pause = lambda: args.think and stop.wait(args.think * (0.5 + secrets.randbelow(1000) / 1000))

            def go(what, path, form=None):
                t = time.perf_counter()
                try:
                    status, page = b.send(path, form)
                except OSError as e:
                    status, page = 0, str(e)
                with lock:
                    seen[what].append(time.perf_counter() - t)
                    if status != (200 if form is None else 302):
                        wrong.append((status, path, re.sub(r"\s+", " ", re.sub("<[^>]+>", " ", "".join(re.findall(r'class="flash[^>]*>.*?<', page, re.S)))[:100])))
                pause()
            stop.wait(n * args.think / count if args.think else 0)
            while not stop.is_set():
                turn += 1
                go("page", ["/encounters/", "/patients/?q=Alharbi" + str(n), f"/emr/?doctor_id={doctors[n % len(doctors)]}", "/nursing/", "/billing/"][turn % 5])
                what = (turn + n) % 3
                if what == 0:
                    with lock:
                        pid = free.pop()
                    go("save", "/encounters/new", {"patient_id": pid, "doctor_id": doctors[(turn * 7 + n) % len(doctors)], "encounter_type_id": kind,
                                                   "visit_type": "New", "payer_type": "Self pay", "encounter_type": "OP"})
                elif what == 1:
                    go("save", f"/nursing/encounter/{visits[(n * 5 + turn) % len(visits)]}/call", {})
                else:
                    with lock:
                        bid = unpaid.pop()
                    go("save", f"/billing/{bid}/pay", {"amount": "200", "mode": "Cash"})
        threads = [threading.Thread(target=work, args=(n,)) for n in range(count)]
        start = time.time()
        for t in threads:
            t.start()
        time.sleep(args.seconds)
        stop.set()
        for t in threads:
            t.join()
        spent = time.time() - start
        line = f"{count:4} users, {len(places)} facilities, {'saves alone' if args.alone else 'parallel   '}, think {args.think:g} s, {args.processes} process(es): {len(seen['save']) / spent:6.1f} saves/s"
        for what in ("save", "page"):
            x = sorted(seen[what])
            line += f" | {what}: median {statistics.median(x) * 1000:.0f} ms, slowest 1% {x[int(len(x) * .99) - 1 if len(x) > 1 else 0] * 1000:.0f} ms"
        print(line + f" | failed {len(wrong)}", flush=True)
        for w in sorted({w for w in wrong})[:4]:
            print("     ", w)
    finally:
        for s in servers:
            s.kill()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=["data", "pages", "users", "serve"])
    p.add_argument("numbers", nargs="*", type=int)
    p.add_argument("--facilities", type=int, default=1)
    p.add_argument("--alone", action="store_true")
    p.add_argument("--think", type=float, default=5)
    p.add_argument("--processes", type=int, default=1)
    p.add_argument("--seconds", type=int, default=40)
    a_ = p.parse_args()
    if a_.what == "data":
        data(a_.facilities)
    elif a_.what == "pages":
        pages()
    elif a_.what == "serve":
        serve(a_.numbers[0], a_.alone)
    else:
        for n_ in a_.numbers or [1, 10, 50, 100]:
            users(n_, a_)
