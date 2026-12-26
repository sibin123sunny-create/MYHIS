"""NCA ECC controls: tamper-evident audit trail, record-view logging, idle timeout and two-step sign-in (TOTP).

Audit trail (`audit_log`): every row carries the user, action, entity / id, local time, the client address (`ip`) and
an optional `detail`, chained by `hash = HMAC-SHA256(key, prev_hash | user_id | action | entity | entity_id | at | ip |
detail)` where `prev_hash` is the previous row's hash and the key is derived from the app's SECRET_KEY (its fingerprint
is kept in `compliance_settings.audit_key_fp`, so a changed key is told apart from tampering). Triggers refuse UPDATE
and DELETE on `audit_log`; anyone who bypasses them (file access) breaks the chain, which `verify(db)` – the *Audit
Trail* page (User Management, menu `audit_trail`) and `flask --app hms verify-audit` – reports with the first broken
row. Rows written inside a POST share its `BEGIN IMMEDIATE`; elsewhere `chain_insert` takes the write lock itself, so
concurrent requests can't fork the chain. Removing the newest rows can't be seen from the chain alone: keep the last
hash the CLI prints (e.g. in the backup log).

Record views: the GET pages in `VIEW_LOG` (patient record, charts, results, files, bills, IVF, OT…) write a `view`
row for the signed-in user after a 200 response, once per user and record within `VIEW_DEDUP_MIN` minutes.

Idle timeout: `session["last_seen"]` (epoch seconds) is refreshed by every request except automatic reloads
(`?auto=1`, the ER board) and is checked in `auth.load_user`; after `compliance_settings.idle_minutes` (default 30)
without activity the session ends. In the browser `common.js` reloads the page with `?auto=1` when that time has
passed without input (so an unattended screen stops showing patient data) and pings `auth.keepalive` at most once a
minute while the user types or clicks.

Two-step sign-in: RFC 6238 TOTP (SHA-1, 30 s, 6 digits, ±1 step), standard library only. Enrolment shows the key for
an authenticator app (no QR code); a used time step is refused again (`users.mfa_last_step`); failed codes count
towards the sign-in lockout. `compliance_settings.mfa_policy`: Off (default) / Administrators / Everyone – a user the
policy covers enrols during sign-in. An administrator resets a user's enrolment from User Management.
"""
import base64
import hashlib
import hmac
import struct
import time
from datetime import datetime
from urllib.parse import quote

from flask import Blueprint, current_app, g, has_request_context, render_template, request

from . import dbapi
from .db import get_db
from .modules import requires

TRIGGERS = ("""CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
               BEGIN SELECT RAISE(ABORT, 'audit_log rows cannot be changed'); END""",
            """CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
               BEGIN SELECT RAISE(ABORT, 'audit_log rows cannot be deleted'); END""")
VIEW_DEDUP_MIN = 10
POLICIES = ["Off", "Administrators", "Everyone"]


# ---------------------------------------------------------------- audit chain

def chain_key_for(secret):
    secret = secret.encode() if isinstance(secret, str) else secret
    return hmac.new(secret, b"hayah-audit-chain", hashlib.sha256).digest()


def chain_key():
    return chain_key_for(current_app.config["SECRET_KEY"])


def key_fingerprint(key=None):
    return hashlib.sha256(key or chain_key()).hexdigest()[:16]


def row_hash(key, prev, user_id, action, entity, entity_id, at, ip, detail, facility=None):
    msg = "|".join("" if v is None else str(v) for v in (prev, user_id, action, entity, entity_id, at, ip, detail))
    if facility is not None:  # only rows made since there are several facilities (E2-2): older hashes stay valid
        msg += f"|facility {facility}"
    return hmac.new(key, msg.encode(), hashlib.sha256).hexdigest()


def chain_insert(db, action, entity, entity_id=None, detail=None, anonymous=False):
    """`anonymous`: an anonymous incident report – the row keeps no user and no address."""
    user = None if anonymous else g.get("user")
    ip = request.remote_addr if has_request_context() and not anonymous else None
    at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    uid = user["id"] if user else None
    detail = str(detail)[:500] if detail is not None else None
    place = (g.get("facility") or {}).get("id")
    row = (chain_key(), uid, action, entity, entity_id, at, ip, detail, place)
    own = not db.in_transaction
    if own:
        db.begin_write()  # read the last hash and append under the write lock
    if db.engine == "postgresql":
        db.audit_later(row)  # `commit()` writes it, or nothing is saved
    else:
        write_chain(db, [row])
    if own:
        db.commit()


def write_chain(db, rows):
    """Append rows to the chain. The caller holds the only right to write to it."""
    last = db.execute("SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
    prev = last[0] if last and last[0] else ""
    for key, uid, action, entity, entity_id, at, ip, detail, *place in rows:
        place = place[0] if place else None
        h = row_hash(key, prev, uid, action, entity, entity_id, at, ip, detail, place)
        db.execute("""INSERT INTO audit_log (user_id, action, entity, entity_id, at, ip, detail, prev_hash, hash, facility)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (uid, action, entity, entity_id, at, ip, detail, prev, h, place))
        prev = h


def drop_triggers(db):
    if db.engine == "postgresql":
        db.execute("ALTER TABLE audit_log DISABLE TRIGGER USER")
        return
    db.execute("DROP TRIGGER IF EXISTS audit_log_no_update")
    db.execute("DROP TRIGGER IF EXISTS audit_log_no_delete")


def ensure_chain(db):
    """At start: hash rows written before the chain (or reset by a migration), then (re)create the triggers."""
    first = db.execute("SELECT MIN(id) FROM audit_log WHERE hash IS NULL").fetchone()[0]
    key = chain_key()
    if first is not None:
        drop_triggers(db)
        prev = db.execute("SELECT hash FROM audit_log WHERE id < ? AND hash IS NOT NULL ORDER BY id DESC LIMIT 1",
                          (first,)).fetchone()
        prev = prev[0] if prev else ""
        for r in db.execute("SELECT * FROM audit_log WHERE id >= ? ORDER BY id", (first,)).fetchall():
            h = row_hash(key, prev, r["user_id"], r["action"], r["entity"], r["entity_id"], r["at"], r["ip"], r["detail"], r["facility"])
            db.execute("UPDATE audit_log SET prev_hash = ?, hash = ? WHERE id = ?", (prev, h, r["id"]))
            prev = h
    if not db.execute("SELECT audit_key_fp FROM compliance_settings WHERE id = 1").fetchone()[0]:
        db.execute("UPDATE compliance_settings SET audit_key_fp = ? WHERE id = 1", (key_fingerprint(key),))
    if db.engine == "postgresql":  # made by hms/pg/triggers.sql
        db.execute("ALTER TABLE audit_log ENABLE TRIGGER USER")
    else:
        for t in TRIGGERS:
            db.execute(t)
    db.commit()


def verify(db, key=None):
    """{ok, rows, broken_id, reason, key_changed, last_hash}: walks the whole chain in id order. `key`: the chain
    key of another copy (disaster-recovery bundles, `dr.verify_bundle`); default this app's."""
    key = key or chain_key()
    fp = db.execute("SELECT audit_key_fp FROM compliance_settings WHERE id = 1").fetchone()
    key_changed = bool(fp and fp[0] and fp[0] != key_fingerprint(key))
    prev, n = "", 0
    placed = "facility" in dbapi.columns(db, "audit_log")  # not in a bundle made before E2-2
    for r in db.execute("SELECT * FROM audit_log ORDER BY id"):
        n += 1
        if r["hash"] is None:
            return {"ok": False, "rows": n, "broken_id": r["id"], "reason": "a row without a hash was added",
                    "key_changed": key_changed, "last_hash": prev}
        if (r["prev_hash"] or "") != prev:
            return {"ok": False, "rows": n, "broken_id": r["id"],
                    "reason": "the row before it was removed or changed", "key_changed": key_changed, "last_hash": prev}
        if row_hash(key, prev, r["user_id"], r["action"], r["entity"], r["entity_id"], r["at"], r["ip"],
                    r["detail"], r["facility"] if placed else None) != r["hash"]:
            return {"ok": False, "rows": n, "broken_id": r["id"], "reason": "this row was changed",
                    "key_changed": key_changed, "last_hash": prev}
        prev = r["hash"]
    return {"ok": True, "rows": n, "broken_id": None, "reason": None, "key_changed": key_changed, "last_hash": prev}


# ---------------------------------------------------------------- record views

# GET endpoint → (audited entity, view argument holding its id); print pages are audited by their own views
VIEW_LOG = {
    "patients.view": ("patient", "pid"), "patients.photo": ("patient", "pid"), "emr.chart": ("patient", "pid"),
    "emr.photo": ("patient", "pid"), "dental.chart": ("patient", "pid"), "dental.perio": ("patient", "pid"),
    "emr.diag_result": ("diag_result", "rid"), "emr.report_file": ("patient_report", "rid"),
    "diag.file": ("diag_file", "fid"), "emr.prescription": ("encounter", "eid"),
    "encounters.view": ("encounter", "eid"), "er.details": ("encounter", "eid"), "nursing.record": ("encounter", "eid"),
    "adt.view": ("admission", "aid"), "ipbilling.account": ("admission", "aid"), "ipemr.summary": ("admission", "aid"),
    "mar.patient": ("admission", "aid"), "io.patient": ("admission", "aid"), "billing.view": ("bill", "bid"),
    "notes.view": ("clinical_note", "nid"), "ivf.view": ("ivf_couple", "cid"), "ivfcycle.view": ("ivf_cycle", "cid"),
    "ivfconsent.scan": ("ivf_consent", "xid"), "ivfdonor.view": ("ivf_donor", "did"),
    "otdoc.view": ("ot_request", "rid"), "otcase.case": ("ot_request", "rid"), "claims.view": ("insurance_claim", "cid"),
    "nphies_msg.view": ("nphies_message", "mid"), "incidents.view": ("incident", "iid"),
    "lab.entry": ("service_order", "oid"), "radiology.report": ("service_order", "oid"),
    "cardiology.report": ("service_order", "oid"), "hl7.view": ("hl7_message", "mid"),
    "bbdonor.view": ("bb_donor", "did"), "bbdonor.donation_view": ("bb_donation", "eid"),
}


def log_view(response):
    """after_request: a `view` audit row for the record pages in VIEW_LOG (once per user and record per window)."""
    try:
        spec = VIEW_LOG.get(request.endpoint or "")
        if (spec is None or request.method != "GET" or response.status_code != 200 or g.get("user") is None
                or request.args.get("auto")):
            return response
        entity, arg = spec
        rid = (request.view_args or {}).get(arg)
        db = get_db()
        if db.in_transaction:
            return response  # a view that left writes uncommitted: don't commit them on its behalf
        seen = db.execute(f"""SELECT 1 FROM audit_log WHERE user_id = ? AND action = 'view' AND entity = ? AND entity_id = ?
                              AND at >= datetime('now', 'localtime', '-{VIEW_DEDUP_MIN} minutes') LIMIT 1""",
                          (g.user["id"], entity, rid)).fetchone()
        if not seen:
            chain_insert(db, "view", entity, rid)
    except Exception:  # never break the page because of logging
        db = g.get("db")
        if db is not None and db.in_transaction:
            db.rollback()  # the half-written audit row; nothing else is open here (checked above)
        current_app.logger.exception("view audit failed")
    return response


# ---------------------------------------------------------------- settings, idle timeout

def settings(db):
    r = db.execute("SELECT * FROM compliance_settings WHERE id = 1").fetchone()
    return r or {"idle_minutes": 30, "mfa_policy": "Off"}


def idle_minutes(db):
    return settings(db)["idle_minutes"] or 30


def mfa_required(db, user):
    policy = settings(db)["mfa_policy"] or "Off"
    return policy == "Everyone" or (policy == "Administrators" and user["role"] == "admin")


# ---------------------------------------------------------------- TOTP (RFC 6238)

def new_secret():
    import secrets
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _key(secret):
    s = secret.upper().replace(" ", "")
    return base64.b32decode(s + "=" * (-len(s) % 8))


def hotp(key, counter, digits=6):
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[o:o + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def totp_step(t=None):
    return int((t if t is not None else time.time()) // 30)


def check_code(secret, code, last_step=None, t=None):
    """The matching time step (current ±1, not already used), else None."""
    code = "".join(ch for ch in (code or "") if ch.isdigit())
    if len(code) != 6 or not secret:
        return None
    now = totp_step(t)
    key = _key(secret)
    for step in (now, now - 1, now + 1):
        if last_step is not None and step <= last_step:
            continue
        if hmac.compare_digest(hotp(key, step), code):
            return step
    return None


def otpauth_uri(secret, username):
    label = quote(f"Hayah:{username}")
    return f"otpauth://totp/{label}?secret={secret}&issuer=Hayah&digits=6&period=30"


def grouped(secret):
    return " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))


def _code_hash(code):
    return hashlib.sha256(code.encode()).hexdigest()


def new_recovery_codes(db, user_id, n=8):
    """Replace the user's one-time recovery codes; returns the plain codes (shown once). The caller commits."""
    import secrets
    db.execute("DELETE FROM mfa_recovery_codes WHERE user_id = ?", (user_id,))
    codes = [secrets.token_hex(5).upper() for _ in range(n)]
    db.executemany("INSERT INTO mfa_recovery_codes (user_id, code_hash) VALUES (?, ?)",
                   [(user_id, _code_hash(c)) for c in codes])
    return codes


def use_recovery_code(db, user_id, code):
    """Consume a recovery code (each works once). Returns True when it was valid."""
    code = (code or "").strip().upper().replace(" ", "").replace("-", "")
    if not code:
        return False
    r = db.execute("SELECT id FROM mfa_recovery_codes WHERE user_id = ? AND code_hash = ? AND used_at IS NULL",
                   (user_id, _code_hash(code))).fetchone()
    if r is None:
        return False
    db.execute("UPDATE mfa_recovery_codes SET used_at = datetime('now', 'localtime') WHERE id = ?", (r["id"],))
    return True


# ---------------------------------------------------------------- Audit Trail page

bp = Blueprint("audittrail", __name__, url_prefix="/admin/audit")


@bp.route("/")
@requires("audit_trail", "view")
def index():
    db = get_db()
    f = request.args
    where, params = [], []
    if g.get("several_facilities"):  # one chain for the group, but each facility reads its own rows; older ones belong to the first
        where.append("COALESCE(a.facility, (SELECT MIN(id) FROM facilities)) = ?"); params.append(g.facility["id"])
    if f.get("user_id", type=int):
        where.append("a.user_id = ?"); params.append(f.get("user_id", type=int))
    if f.get("action"):
        where.append("a.action = ?"); params.append(f.get("action"))
    if f.get("entity"):
        where.append("a.entity = ?"); params.append(f.get("entity"))
    if f.get("entity_id", type=int) is not None and f.get("entity_id"):
        where.append("a.entity_id = ?"); params.append(f.get("entity_id", type=int))
    if f.get("from"):
        where.append("a.at >= ?"); params.append(f.get("from"))
    if f.get("to"):
        where.append("a.at < date(?, '+1 day')"); params.append(f.get("to"))
    rows = db.execute(f"""SELECT a.*, u.full_name, u.username FROM audit_log a LEFT JOIN users u ON u.id = a.user_id
                          {('WHERE ' + ' AND '.join(where)) if where else ''} ORDER BY a.id DESC LIMIT 300""",
                      params).fetchall()
    check = verify(db) if f.get("verify") else None
    if check is not None:
        from .db import audit
        audit("verify_audit", "audit_log", None, "ok" if check["ok"] else f"broken at {check['broken_id']}")
        db.commit()
    return render_template("admin/audit.html", rows=rows, f=f, check=check,
                           users=db.execute("SELECT id, full_name FROM users ORDER BY full_name").fetchall(),
                           actions=[r[0] for r in db.execute("SELECT DISTINCT action FROM audit_log ORDER BY action")],
                           entities=[r[0] for r in db.execute("SELECT DISTINCT entity FROM audit_log ORDER BY entity")])


@bp.route("/settings", methods=("POST",))
@requires("audit_trail", "edit")
def save_settings():
    from flask import flash, redirect, url_for
    from .db import audit
    from .errors import RuleError
    db = get_db()
    f = request.form
    idle = f.get("idle_minutes", type=int)
    if idle is None or not 5 <= idle <= 240:
        raise RuleError("Idle timeout: 5 to 240 minutes.", back=url_for("audittrail.index"))
    policy = f.get("mfa_policy")
    if policy not in POLICIES:
        raise RuleError("Choose who must use two-step sign-in.", back=url_for("audittrail.index"))
    db.execute("UPDATE compliance_settings SET idle_minutes = ?, mfa_policy = ? WHERE id = 1", (idle, policy))
    audit("security_settings", "compliance_settings", 1, f"idle {idle} min, two-step {policy}")
    db.commit()
    flash(f"Security settings saved: sign-out after {idle} idle minutes; two-step sign-in "
          + {"Off": "optional for everyone.", "Administrators": "required for administrators.",
             "Everyone": "required for everyone."}[policy], "success")
    return redirect(url_for("audittrail.index"))


# ---------------- request hardening (OWASP CSRF cheat sheet, API Security Top 10) ----------------

import threading as _threading
import time as _time
from urllib.parse import urlsplit as _urlsplit



def cross_site_problem(app):
    """True when a POST comes from another site: Fetch Metadata (Sec-Fetch-Site, sent by modern browsers over HTTPS /
    localhost) first, else the Origin header compared with this host (and HMS_TRUSTED_ORIGINS). Requests without
    either header (old browsers, scripts, tests) are left to the CSRF token check."""
    from flask import request
    site = request.headers.get("Sec-Fetch-Site")
    if site:
        return site not in ("same-origin", "none")
    origin = request.headers.get("Origin")
    if not origin:
        return False
    if origin == "null":
        return True
    trusted = {o.lower() for o in app.config.get("TRUSTED_ORIGINS") or []}
    if origin.lower().rstrip("/") in trusted:
        return False
    return _urlsplit(origin).netloc.lower() != request.host.lower()


def rate_limited(app):
    """Sliding one-minute window per user (or address) and endpoint; True when over JSON_RATE_LIMIT.
    In memory, per process: enough to stop one login from scripting mass lookups."""
    from flask import g, request
    limit = app.config.get("JSON_RATE_LIMIT") or 0
    if limit <= 0:
        return False
    who = g.user["id"] if getattr(g, "user", None) else request.remote_addr
    key = (who, request.endpoint)
    now = _time.monotonic()
    store = app.extensions.setdefault("hms_rate", {"hits": {}, "lock": _threading.Lock()})  # per app, not per process
    _RATE, _RATE_LOCK = store["hits"], store["lock"]
    with _RATE_LOCK:
        hits = [t for t in _RATE.get(key, []) if now - t < 60]
        over = len(hits) >= limit
        if not over:
            hits.append(now)
        _RATE[key] = hits
        if len(_RATE) > 20000:  # forget idle keys
            for k in [k for k, v in _RATE.items() if not v or now - v[-1] >= 60]:
                _RATE.pop(k, None)
    if over:
        app.logger.warning("rate limit: user %s endpoint %s", who, request.endpoint)
    return over


# ---------------- CSV exports: no spreadsheet formulas from data (OWASP CSV injection) ----------------

_NUMBER = __import__("re").compile(r"^[-+]?\d+(\.\d+)?$")


def csv_cell(v):
    """A text cell that a spreadsheet would run as a formula (=, +, -, @, tab, CR at the start) gets a leading
    apostrophe; numbers (also negative ones) are left alone."""
    if isinstance(v, str) and v and v[0] in "=+-@\t\r" and not _NUMBER.match(v):
        return "'" + v
    return v


class _SafeWriter:
    def __init__(self, w):
        self._w = w

    def writerow(self, row):
        return self._w.writerow([csv_cell(v) for v in row])

    def writerows(self, rows):
        for r in rows:
            self.writerow(r)


def csv_writer(buf, **kw):
    """csv.writer that neutralises formula cells (use for every export)."""
    import csv
    return _SafeWriter(csv.writer(buf, **kw))
