"""Disaster recovery: a standby server that can take over with the last good backup (plan phase 57a).

**Recovery bundle** (`make_bundle`, `flask --app hms dr-bundle`, or *Create bundle now* on User Management →
Backup & Recovery, menu `dr_backup` view / run / edit, granted by hand): one folder `hms-dr-YYYYMMDD-HHMMSS/` with

- `app/` – the code that runs the HIS (`hms/`: back end, templates and static files = the front end;
  `requirements.txt`), so the standby runs exactly the code that matches the database;
- `data/hms.sqlite` (online copy, integrity-checked), `data/uploads/`, `data/secret_key` (the key the audit chain,
  sessions and two-step sign-in depend on; left out when it comes from `HMS_SECRET_KEY`, which must then be set on the
  standby by hand);
- `manifest.json` – SHA-256 and size of every file, rows per table, code version (git commit), key fingerprint,
  audit-chain length and last hash.

Work happens in a `.partial` folder renamed at the end, so the standby never sees half a bundle.

**Pull, never push** (`pull`, `flask --app hms dr-pull --from <folder>` on the standby): the main server writes
bundles into its own folder (shared read-only); the standby copies new ones into its store. The main server holds no
credentials for the standby, so ransomware there can't reach the standby's copies, and the pull never deletes
anything at the source. Each bundle is verified before it is accepted (`verify_bundle`): every file's hash, no
extra files (nothing added or changed after the bundle was written), database integrity, rows per table, the audit chain with the bundled key, the key
pinned on the first good pull, and that the audit chain continues the previous accepted bundle (it is append-only:
a shorter or different chain means older data was changed). A failed bundle goes to `rejected/`, the pull exits
with an error, and older good bundles stay. A sharp fall in patients / encounters / bills / admissions marks a
bundle **suspect** (kept, but never chosen as "latest"), and so does code that changed without a new git commit
(malware editing `hms/` on the main server would otherwise be bundled with valid hashes). The pull fails (exit 1)
when the newest good bundle is older than `--max-age` hours: the main server stopped making them.

**Generations**: the standby keeps the newest `keep` good bundles plus the newest of each of the last `days` days,
never fewer than `keep`; `store/index.json` is its ledger, `dr-status` prints it.

**Restore** (`restore`, `flask --app hms dr-restore --into <folder>`): verifies the chosen bundle again (default the
newest good one), moves anything already in the folder aside, and lays out `<folder>/hms`, `requirements.txt` and
`<folder>/instance/` (database, uploads, key) plus `instance/dr_restored.json`. On its first start the restored app
writes a `dr_restore` audit row, and until an administrator dismisses it every page shows that the system runs from
the backup of a given time, so anything recorded later must be re-entered from paper / downtime records.

No live replication with SQLite: the data-loss window is the bundle interval. Bundles are not encrypted (no
encryption library yet): keep both folders on encrypted volumes."""
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import click
from flask import Blueprint, current_app, flash, g, redirect, render_template, url_for

from . import security
from .db import audit, copy_database, get_db, move_into_place
from .modules import requires

bp = Blueprint("dr", __name__, url_prefix="/admin/recovery")

PREFIX = "hms-dr-"
NAME_RE = re.compile(r"^hms-dr-(\d{8})-(\d{6})(?:-\d+)?$")
FORMAT = 1
WATCH = ("patients", "encounters", "bills", "admissions")  # a sharp fall here marks a bundle suspect
SUSPECT_MIN_ROWS, SUSPECT_FALL = 50, 0.8
MARKER = "dr_restored.json"


# ---------------------------------------------------------------- paths and small helpers

def app_root():
    """The folder holding the `hms` package (and requirements.txt)."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def bundle_folder():
    return (current_app.config.get("DR_DIR") or os.environ.get("HMS_DR_DIR")
            or os.path.join(current_app.instance_path, "dr-bundles"))


def store_folder():
    return current_app.config.get("DR_STORE") or os.path.join(current_app.instance_path, "dr-standby")


def marker_path():
    return current_app.config.get("DR_MARKER") or os.path.join(current_app.instance_path, MARKER)


def interval_hours():
    return float(current_app.config.get("DR_INTERVAL_HOURS") or os.environ.get("HMS_DR_INTERVAL_HOURS") or 1)


def scheduled_hours(db):
    """The bundle job's interval when it is scheduled (Scheduled Jobs), else HMS_DR_INTERVAL_HOURS."""
    r = db.execute("SELECT every_minutes, active FROM scheduled_jobs WHERE key = 'dr_bundle'").fetchone()
    return r["every_minutes"] / 60 if r and r["active"] else interval_hours()


def stamp_of(name):
    m = NAME_RE.match(name)
    return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S") if m else None


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _files(folder):
    """Relative POSIX paths of every file under `folder`."""
    out = []
    for root, _dirs, names in os.walk(folder):
        for n in names:
            out.append(Path(root, n).relative_to(folder).as_posix())
    return sorted(out)


def _write_json(path, data):
    tmp = str(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    move_into_place(tmp, path)


def _read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def git_commit(root=None):
    """The checked-out commit, read from .git without running git; None outside a checkout."""
    git = os.path.join(root or app_root(), ".git")
    try:
        with open(os.path.join(git, "HEAD"), encoding="utf-8") as f:
            head = f.read().strip()
        if not head.startswith("ref: "):
            return head[:40]
        ref = head[5:]
        path = os.path.join(git, *ref.split("/"))
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return f.read().strip()[:40]
        with open(os.path.join(git, "packed-refs"), encoding="utf-8") as f:
            for line in f:
                if line.strip().endswith(" " + ref):
                    return line.split()[0][:40]
    except OSError:
        pass
    return None


def key_from_environment():
    return bool(os.environ.get("HMS_SECRET_KEY"))


# ---------------------------------------------------------------- main server: bundles

def make_bundle(dest=None, keep=12, include_key=None, protect=()):
    """Write a recovery bundle into `dest` (default `bundle_folder()`), keep the newest `keep` there (0 = all;
    names in `protect` – not yet copied off-site – are never removed). Returns (folder, manifest). Raises RuntimeError / OSError / sqlite3.Error on failure (nothing left behind)."""
    dest = dest or bundle_folder()
    os.makedirs(dest, exist_ok=True)
    now = datetime.now()
    name = PREFIX + now.strftime("%Y%m%d-%H%M%S")
    final, n = os.path.join(dest, name), 1
    while os.path.exists(final) or os.path.exists(final + ".partial"):
        n += 1
        final = os.path.join(dest, f"{PREFIX}{now:%Y%m%d-%H%M%S}-{n}")
    work = final + ".partial"
    if include_key is None:
        include_key = not key_from_environment()
    os.makedirs(os.path.join(work, "data"))
    try:
        counts = copy_database(os.path.join(work, "data", "hms.sqlite"))
        con = sqlite3.connect(os.path.join(work, "data", "hms.sqlite"))
        try:
            last = con.execute("SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
        finally:
            con.close()
        uploads = current_app.config.get("UPLOAD_DIR")
        if uploads and os.path.isdir(uploads):
            shutil.copytree(uploads, os.path.join(work, "data", "uploads"))
        secret = current_app.config["SECRET_KEY"]
        if include_key:
            with open(os.path.join(work, "data", "secret_key"), "w", encoding="utf-8") as f:
                f.write(secret if isinstance(secret, str) else secret.decode())
        root = app_root()
        shutil.copytree(os.path.join(root, "hms"), os.path.join(work, "app", "hms"),
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for extra in ("requirements.txt", "README.md"):
            if os.path.exists(os.path.join(root, extra)):
                shutil.copy2(os.path.join(root, extra), os.path.join(work, "app", extra))
        files = {}
        for rel in _files(work):
            p = os.path.join(work, *rel.split("/"))
            files[rel] = {"sha256": sha256(p), "size": os.path.getsize(p)}
        code = sorted((k, v["sha256"]) for k, v in files.items() if k.startswith("app/"))
        manifest = {
            "format": FORMAT, "name": os.path.basename(final), "created_at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "host": socket.gethostname(),
            "code": {"commit": git_commit(root), "hash": hashlib.sha256(json.dumps(code).encode()).hexdigest()},
            "database": {"integrity": "ok", "tables": counts},
            "audit": {"rows": counts.get("audit_log", 0), "last_hash": last[0] if last else ""},
            "secret_key": "included" if include_key else "environment",
            "key_fp": security.key_fingerprint(security.chain_key_for(secret)),
            "files": files,
        }
        _write_json(os.path.join(work, "manifest.json"), manifest)
        move_into_place(work, final)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    if keep:
        done = sorted(d for d in os.listdir(dest) if NAME_RE.match(d) and os.path.isdir(os.path.join(dest, d)))
        for old in done[:-keep]:
            if old not in protect:
                shutil.rmtree(os.path.join(dest, old), ignore_errors=True)
    return final, manifest


def bundle_size(manifest):
    return sum(f["size"] for f in manifest.get("files", {}).values())


def record_run(db, ok, name=None, manifest=None, error=None, source="Screen"):
    db.execute("""INSERT INTO dr_bundles (name, ok, error, size_bytes, code_commit, source, created_by)
                  VALUES (?, ?, ?, ?, ?, ?, ?)""",
               (name, 1 if ok else 0, (error or "")[:500] or None, bundle_size(manifest) if manifest else None,
                (manifest or {}).get("code", {}).get("commit"), source, g.user["id"] if g.get("user") else None))
    audit("dr_bundle" if ok else "dr_bundle_failed", "dr", None, name or error)
    db.commit()


def run_bundle(source="Screen", dest=None, keep=12):
    db = get_db()
    if db.in_transaction:
        db.commit()  # don't hold the write lock while copying
    from .offsite import pending
    try:
        folder, manifest = make_bundle(dest, keep, protect=set(pending(db)) if dest is None else ())
    except (RuntimeError, OSError, sqlite3.Error) as e:
        record_run(db, False, error=str(e), source=source)
        raise
    record_run(db, True, os.path.basename(folder), manifest, source=source)
    return folder, manifest


def bundles(dest=None):
    """Bundles in the main server's folder, newest first: (name, manifest or None)."""
    dest = dest or bundle_folder()
    if not os.path.isdir(dest):
        return []
    names = sorted((d for d in os.listdir(dest) if NAME_RE.match(d) and os.path.isdir(os.path.join(dest, d))),
                   reverse=True)
    return [(n, _read_json(os.path.join(dest, n, "manifest.json"))) for n in names]


# ---------------------------------------------------------------- verification

def verify_bundle(folder, previous=None, secret=None, pin=None):
    """Check a bundle. `previous`: manifest of the last accepted bundle (chain continuity, sharp falls);
    `secret`: key to check the audit chain with when the bundle has none (HMS_SECRET_KEY on the standby);
    `pin`: key fingerprint the standby trusts. Returns {ok, suspect, errors, warnings, manifest}."""
    errors, warnings, suspect = [], [], []
    out = {"ok": False, "suspect": suspect, "errors": errors, "warnings": warnings, "manifest": None}
    manifest = _read_json(os.path.join(folder, "manifest.json"))
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT or not isinstance(manifest.get("files"), dict):
        errors.append("manifest.json is missing, unreadable or of an unknown format")
        return out
    out["manifest"] = manifest
    listed = manifest["files"]
    actual = set(_files(folder)) - {"manifest.json"}
    for rel in sorted(set(listed) - actual):
        errors.append(f"missing file: {rel}")
    for rel in sorted(actual - set(listed)):
        errors.append(f"file not in the manifest: {rel}")
    for rel in sorted(set(listed) & actual):
        p = os.path.join(folder, *rel.split("/"))
        if os.path.getsize(p) != listed[rel].get("size") or sha256(p) != listed[rel].get("sha256"):
            errors.append(f"file changed or damaged: {rel}")
    if errors:
        return out
    dbfile = os.path.join(folder, "data", "hms.sqlite")
    keyfile = os.path.join(folder, "data", "secret_key")
    if os.path.exists(keyfile):
        with open(keyfile, encoding="utf-8") as f:
            secret = f.read().strip()
    try:
        con = sqlite3.connect(Path(dbfile).resolve().as_uri() + "?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            check = con.execute("PRAGMA integrity_check").fetchone()[0]
            if check != "ok":
                errors.append(f"database integrity check failed: {check}")
                return out
            for t, n in (manifest.get("database", {}).get("tables") or {}).items():
                real = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                if real != n:
                    errors.append(f"table {t} has {real} rows, the manifest says {n}")
            if secret:
                key = security.chain_key_for(secret)
                if security.key_fingerprint(key) != manifest.get("key_fp"):
                    errors.append("the secret key does not match the manifest's key fingerprint")
                else:
                    res = security.verify(con, key)
                    if not res["ok"]:
                        errors.append(f"audit trail broken at entry {res['broken_id']}: {res['reason']}")
                    elif res["last_hash"] != (manifest.get("audit") or {}).get("last_hash"):
                        errors.append("the audit trail does not end where the manifest says")
            else:
                warnings.append("audit trail not checked: the key is not in the bundle (set HMS_SECRET_KEY here)")
            if pin and manifest.get("key_fp") != pin:
                errors.append(f"made with a different secret key ({manifest.get('key_fp')}) than the one this standby "
                              f"trusts ({pin}); if the key was changed on purpose, pull with --repin")
            if previous and not errors:
                prev_audit = previous.get("audit") or {}
                if (manifest.get("audit") or {}).get("rows", 0) < prev_audit.get("rows", 0):
                    errors.append("the audit trail is shorter than in the previous backup")
                elif prev_audit.get("last_hash") and not con.execute(
                        "SELECT 1 FROM audit_log WHERE hash = ?", (prev_audit["last_hash"],)).fetchone():
                    errors.append("the audit trail does not continue the previous backup (older records were changed, "
                                  "or this is another system); if expected, pull with --repin")
                pc, nc = previous.get("code") or {}, manifest.get("code") or {}
                if pc.get("hash") and nc.get("hash") != pc.get("hash") and nc.get("commit") == pc.get("commit"):
                    suspect.append("the code changed without a new version (git commit): check the main server for "
                                   "tampering, or commit the change")
                prev_t = (previous.get("database") or {}).get("tables") or {}
                now_t = manifest["database"]["tables"]
                for t in WATCH:
                    a, b = prev_t.get(t, 0), now_t.get(t, 0)
                    if a >= SUSPECT_MIN_ROWS and b < a * SUSPECT_FALL:
                        suspect.append(f"{t}: {b} rows, {a} in the previous backup")
        finally:
            con.close()
    except sqlite3.Error as e:
        errors.append(f"database cannot be read: {e}")
    out["ok"] = not errors
    return out


# ---------------------------------------------------------------- standby: pull, generations, status

def _index(store):
    idx = _read_json(os.path.join(store, "index.json"), {}) or {}
    idx.setdefault("bundles", {})
    return idx


def accepted(idx, good_only=False):
    """Accepted bundle names, oldest first (good_only: not suspect)."""
    return sorted(n for n, b in idx["bundles"].items()
                  if b["result"] == "ok" or (b["result"] == "suspect" and not good_only))


def prune(store, idx, keep=48, days=30, now=None):
    """Keep the newest `keep` good bundles and the newest of each of the last `days` days (never fewer than
    `keep`); suspect and rejected bundles go once older than `days` days. Returns removed names."""
    now = now or datetime.now()
    cutoff = now - timedelta(days=days)
    good = accepted(idx, good_only=True)
    keepset = set(good[-keep:]) if keep else set(good)
    if days:
        per_day = {}
        for n in good:
            if stamp_of(n) >= cutoff:
                per_day[stamp_of(n).date()] = n
        keepset |= set(per_day.values())
    removed = []
    for n, b in list(idx["bundles"].items()):
        if b["result"] == "ok":
            gone = n not in keepset and len(good) > keep
        else:
            gone = stamp_of(n) < cutoff
        if gone:
            sub = "bundles" if b["result"] != "rejected" else "rejected"
            shutil.rmtree(os.path.join(store, sub, n), ignore_errors=True)
            del idx["bundles"][n]
            removed.append(n)
            if b["result"] == "ok":
                good.remove(n)
    return removed


def pull(source, store=None, keep=48, days=30, repin=False, max_age=None):
    """Copy new bundles from `source` into the standby store, verify each, keep generations.
    Returns {"accepted": [...], "suspect": [...], "rejected": [(name, errors)], "removed": [...], "notices": [...],
    "stale": hours or None} – stale when the newest good bundle is older than `max_age` hours (the main server
    stopped making bundles: crashed, full, encrypted)."""
    store = store or store_folder()
    if not os.path.isdir(source):
        raise click.ClickException(f"The main server's bundle folder can't be reached: {source}")
    for sub in ("bundles", "rejected", ".incoming"):
        os.makedirs(os.path.join(store, sub), exist_ok=True)
    idx = _index(store)
    secret = os.environ.get("HMS_SECRET_KEY")
    out = {"accepted": [], "suspect": [], "rejected": [], "removed": [], "notices": [], "stale": None}
    names = sorted(d for d in os.listdir(source) if NAME_RE.match(d) and os.path.isdir(os.path.join(source, d)))
    for name in names:
        if name in idx["bundles"]:
            continue
        acc = accepted(idx)
        if acc and name < acc[-1]:
            continue  # older than what we already have: not a new generation
        incoming = os.path.join(store, ".incoming", name)
        shutil.rmtree(incoming, ignore_errors=True)
        try:
            shutil.copytree(os.path.join(source, name), incoming)
        except OSError as e:
            shutil.rmtree(incoming, ignore_errors=True)
            out["rejected"].append((name, [f"copy failed: {e}"]))
            continue  # not recorded: tried again on the next pull
        prev = None
        good = accepted(idx, good_only=True)
        if acc and not repin:
            prev = _read_json(os.path.join(store, "bundles", acc[-1], "manifest.json"))
        pin = None if repin else (idx.get("pin") or {}).get("key_fp")
        res = verify_bundle(incoming, previous=prev, secret=secret, pin=pin)
        if res["ok"] and prev and good and good[-1] != acc[-1]:  # sharp falls are judged against the last good one
            good_prev = _read_json(os.path.join(store, "bundles", good[-1], "manifest.json"))
            res["suspect"] = verify_bundle(incoming, previous=good_prev, secret=secret, pin=pin)["suspect"]
        entry = {"pulled_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                 "created_at": (res["manifest"] or {}).get("created_at"), "warnings": res["warnings"]}
        if res["ok"] and prev:
            old_req = (prev.get("files") or {}).get("app/requirements.txt", {}).get("sha256")
            new_req = res["manifest"]["files"].get("app/requirements.txt", {}).get("sha256")
            if old_req != new_req:
                out["notices"].append(f"{name}: requirements.txt changed – update the standby's virtual environment")
        if res["ok"]:
            entry["result"] = "suspect" if res["suspect"] else "ok"
            entry["reasons"] = res["suspect"]
            move_into_place(incoming, os.path.join(store, "bundles", name))
            out["suspect" if res["suspect"] else "accepted"].append(name)
            if repin or not idx.get("pin"):
                idx["pin"] = {"key_fp": res["manifest"]["key_fp"], "since": name}
                repin = False
        else:
            entry["result"], entry["reasons"] = "rejected", res["errors"]
            move_into_place(incoming, os.path.join(store, "rejected", name))
            out["rejected"].append((name, res["errors"]))
        idx["bundles"][name] = entry
    out["removed"] = prune(store, idx, keep, days)
    good = accepted(idx, good_only=True)
    if max_age:
        hours = (datetime.now() - stamp_of(good[-1])).total_seconds() / 3600 if good else None
        if hours is None or hours > max_age:
            out["stale"] = hours
    idx["last_pull"] = {"at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "source": source,
                        "accepted": len(out["accepted"]), "suspect": len(out["suspect"]),
                        "rejected": len(out["rejected"])}
    _write_json(os.path.join(store, "index.json"), idx)
    return out


def latest_good(store=None):
    store = store or store_folder()
    good = accepted(_index(store), good_only=True)
    return good[-1] if good else None


# ---------------------------------------------------------------- restore and the banner

def restore(target, bundle=None, store=None, force=False):
    """Lay out a runnable copy of the HIS from a verified bundle in `target` (see the module doc).
    Returns {"bundle", "created_at", "target", "moved_aside"}."""
    store = store or store_folder()
    bundle = bundle or latest_good(store)
    if not bundle:
        raise click.ClickException(f"No verified bundle in {store}: run dr-pull first.")
    src = bundle if os.path.isdir(bundle) else os.path.join(store, "bundles", bundle)
    if not os.path.isdir(src):
        raise click.ClickException(f"Bundle not found: {bundle}")
    pin = (_index(store).get("pin") or {}).get("key_fp")
    res = verify_bundle(src, secret=os.environ.get("HMS_SECRET_KEY"), pin=pin)
    if not res["ok"]:
        raise click.ClickException("The bundle failed verification, nothing was restored:\n  " + "\n  ".join(res["errors"]))
    m = res["manifest"]
    moved = None
    if os.path.exists(target) and os.listdir(target):
        if not force:
            raise click.ClickException(f"{target} is not empty: use --force to move what is there aside.")
        moved = f"{target.rstrip(os.sep + '/')}.replaced-{datetime.now():%Y%m%d-%H%M%S}"
        move_into_place(target, moved)
    os.makedirs(target, exist_ok=True)
    for item in os.listdir(os.path.join(src, "app")):
        s = os.path.join(src, "app", item)
        (shutil.copytree if os.path.isdir(s) else shutil.copy2)(s, os.path.join(target, item))
    inst = os.path.join(target, "instance")
    os.makedirs(inst, exist_ok=True)
    shutil.copy2(os.path.join(src, "data", "hms.sqlite"), os.path.join(inst, "hms.sqlite"))
    if os.path.isdir(os.path.join(src, "data", "uploads")):
        shutil.copytree(os.path.join(src, "data", "uploads"), os.path.join(inst, "uploads"))
    if os.path.exists(os.path.join(src, "data", "secret_key")):
        shutil.copy2(os.path.join(src, "data", "secret_key"), os.path.join(inst, "secret_key"))
    _write_json(os.path.join(inst, MARKER), {
        "bundle": m["name"], "backup_time": m["created_at"], "backup_host": m.get("host"),
        "restored_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "restored_on": socket.gethostname(),
        "secret_key": m.get("secret_key"), "code_commit": (m.get("code") or {}).get("commit"),
        "logged": False, "dismissed_at": None, "dismissed_by": None})
    return {"bundle": m["name"], "created_at": m["created_at"], "target": target, "moved_aside": moved,
            "key_in_bundle": m.get("secret_key") == "included"}


def restored_info():
    """The restore marker of this installation, or None."""
    return _read_json(marker_path())


def log_restore(db):
    """At start (`db.migrate`): the first start after a restore writes the `dr_restore` audit row."""
    info = restored_info()
    if info and not info.get("logged"):
        audit("dr_restore", "dr", None,
              f"restored from {info.get('bundle')} (backup {info.get('backup_time')}) on {info.get('restored_on')}")
        db.commit()
        info["logged"] = True
        _write_json(marker_path(), info)


@bp.app_context_processor
def _banner():
    def dr_banner():
        if "dr_banner" not in g:
            info = restored_info()
            g.dr_banner = info if info and not info.get("dismissed_at") else None
        return g.dr_banner
    return {"dr_banner": dr_banner}


# ---------------------------------------------------------------- page

@bp.route("/")
@requires("dr_backup", "view")
def index():
    db = get_db()
    items = bundles()
    newest_ok = next((m for _n, m in items if m), None)
    age = None
    if newest_ok:
        age = (datetime.now() - datetime.strptime(newest_ok["created_at"], "%Y-%m-%d %H:%M:%S")).total_seconds() / 3600
    runs = db.execute("""SELECT b.*, u.full_name AS by_name FROM dr_bundles b LEFT JOIN users u ON u.id = b.created_by
                         ORDER BY b.id DESC LIMIT 20""").fetchall()
    from . import jobs, offsite
    return render_template("dr/index.html", items=items[:30], total=len(items), runs=runs, age=age,
                           interval=scheduled_hours(db), folder=bundle_folder(), key_env=key_from_environment(),
                           restored=restored_info(), size=bundle_size, targets=offsite.status(db),
                           worker=jobs.worker_state(db))


@bp.route("/run", methods=("POST",))
@requires("dr_backup", "run")
def run_now():
    from .offsite import copy_pending
    try:
        folder, manifest = run_bundle("Screen")
    except (RuntimeError, OSError, sqlite3.Error) as e:
        flash(f"The bundle could not be made: {e}", "error")
    else:
        flash(f"Recovery bundle {os.path.basename(folder)} written ({bundle_size(manifest) // 1024} KB).", "success")
        out = copy_pending(get_db())
        if out["copied"]:
            flash(f"Copied off-site: {len(out['copied'])} copy(ies).", "success")
        for _b, t, e in out["failed"][:3]:
            flash(f"Off-site copy to {t} failed: {e}", "error")
    return redirect(url_for("dr.index"))


@bp.route("/dismiss", methods=("POST",))
@requires("dr_backup", "edit")
def dismiss():
    info = restored_info()
    if info and not info.get("dismissed_at"):
        info["dismissed_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        info["dismissed_by"] = g.user["full_name"]
        _write_json(marker_path(), info)
        audit("dr_banner_dismissed", "dr", None, info.get("bundle"))
        get_db().commit()
        flash("The restore notice is no longer shown to users.", "success")
    return redirect(url_for("dr.index"))


# ---------------------------------------------------------------- commands

def register_cli(app):
    @app.cli.command("dr-bundle")
    @click.option("--to", "dest", default=None, help="Bundle folder (default HMS_DR_DIR, else instance/dr-bundles); "
                                                     "off-site copies are made only from the default folder.")
    @click.option("--keep", default=12, show_default=True,
                  help="Bundles kept in that folder (0 = all); the standby keeps the generations.")
    @click.option("--no-copy", is_flag=True, help="Don't copy to the off-site targets (NAS / SAN / S3) now.")
    def dr_bundle_command(dest, keep, no_copy):
        """Main server: write a recovery bundle (code, database, uploads, key) for the standby to pull, then copy
        it to the off-site targets (HMS_BACKUP_FOLDERS, HMS_BACKUP_S3_*)."""
        try:
            folder, manifest = run_bundle("CLI", dest, keep)
        except (RuntimeError, OSError, sqlite3.Error) as e:
            raise click.ClickException(f"Bundle failed: {e}")
        click.echo(f"Recovery bundle written to {folder} ({len(manifest['files'])} files, "
                   f"{bundle_size(manifest) // 1024} KB, integrity check ok).")
        if manifest["secret_key"] == "environment":
            click.echo("Note: the secret key comes from HMS_SECRET_KEY and is not in the bundle: "
                       "set the same HMS_SECRET_KEY on the standby.")
        if not no_copy and dest is None:
            _echo_copies()

    def _echo_copies():
        from .offsite import copy_pending, targets
        if not targets():
            click.echo("No off-site target configured (HMS_BACKUP_FOLDERS, HMS_BACKUP_S3_*).")
            return
        out = copy_pending(get_db())
        for b, t in out["copied"]:
            click.echo(f"copied    {b} → {t}")
        for b, t, e in out["failed"]:
            click.echo(f"FAILED    {b} → {t}: {e}")
        if not out["copied"] and not out["failed"]:
            click.echo("Off-site copies are up to date.")
        if out["failed"]:
            raise SystemExit(1)

    @app.cli.command("dr-copy")
    def dr_copy_command():
        """Main server: copy every bundle still missing on an off-site target (NAS / SAN folder, S3)."""
        _echo_copies()

    @app.cli.command("dr-pull")
    @click.option("--from", "source", required=True, help="The main server's bundle folder (a read-only share).")
    @click.option("--store", default=None, help="Standby store (default DR_STORE, else instance/dr-standby).")
    @click.option("--keep", default=48, show_default=True, help="Newest good bundles always kept.")
    @click.option("--days", default=30, show_default=True, help="Also keep the newest bundle of each of these days.")
    @click.option("--repin", is_flag=True, help="Trust the next good bundle as a new starting point (key changed, "
                                                "main server rebuilt).")
    @click.option("--max-age", type=float, default=None,
                  help="Fail when the newest good bundle is older than this many hours (default 2 × HMS_DR_INTERVAL_HOURS).")
    def dr_pull_command(source, store, keep, days, repin, max_age):
        """Standby: copy and verify new recovery bundles from the main server."""
        out = pull(source, store, keep, days, repin, max_age or 2 * interval_hours())
        for n in out["accepted"]:
            click.echo(f"accepted  {n}")
        for n in out["suspect"]:
            click.echo(f"SUSPECT   {n} (kept; rows fell sharply – check the main server)")
        for n, errs in out["rejected"]:
            click.echo(f"REJECTED  {n}: " + "; ".join(errs))
        if not any(out[k] for k in ("accepted", "suspect", "rejected")):
            click.echo("No new bundles.")
        if out["removed"]:
            click.echo(f"{len(out['removed'])} old bundle(s) removed from the store.")
        for n in out["notices"]:
            click.echo(f"NOTICE    {n}")
        if out["stale"] is not None or not latest_good(store):
            age = "no good bundle at all" if out["stale"] is None else f"the newest good bundle is {out['stale']:.1f} h old"
            click.echo(f"STALE     {age}: the main server has stopped making bundles – check it now")
        if out["rejected"] or out["suspect"] or out["stale"] is not None or not latest_good(store):
            raise SystemExit(1)

    @app.cli.command("dr-status")
    @click.option("--store", default=None, help="Standby store (default DR_STORE, else instance/dr-standby).")
    def dr_status_command(store):
        """Standby: what the store holds and when it last pulled."""
        store = store or store_folder()
        idx = _index(store)
        last = idx.get("last_pull")
        click.echo(f"Store: {store}")
        click.echo(f"Last pull: {last['at']} from {last['source']}" if last else "Last pull: never")
        click.echo(f"Trusted key: {(idx.get('pin') or {}).get('key_fp') or '(none yet)'}")
        good = latest_good(store)
        if good:
            hours = (datetime.now() - stamp_of(good)).total_seconds() / 3600
            click.echo(f"Newest good bundle: {good} ({hours:.1f} h old)")
        else:
            click.echo("Newest good bundle: none")
        for n in sorted(idx["bundles"], reverse=True):
            b = idx["bundles"][n]
            why = ("  – " + "; ".join(b.get("reasons") or [])) if b.get("reasons") else ""
            click.echo(f"  {b['result']:<9} {n}{why}")

    @app.cli.command("dr-restore")
    @click.option("--into", "target", required=True, help="Folder to lay the HIS out in (e.g. D:\\HMS-Live).")
    @click.option("--bundle", default=None, help="Bundle name or folder (default: the newest good one).")
    @click.option("--store", default=None, help="Standby store (default DR_STORE, else instance/dr-standby).")
    @click.option("--force", is_flag=True, help="Move anything already in the target folder aside.")
    def dr_restore_command(target, bundle, store, force):
        """Standby: restore the HIS from a verified bundle so it can run here."""
        out = restore(target, bundle, store, force)
        click.echo(f"Restored {out['bundle']} (backup of {out['created_at']}) into {out['target']}.")
        if out["moved_aside"]:
            click.echo(f"What was there before is in {out['moved_aside']}.")
        if not out["key_in_bundle"]:
            click.echo("Set HMS_SECRET_KEY to the main server's key before starting.")
        click.echo("Next: keep the old main server off the network, then start the service from that folder with the "
                   "standby's prepared environment, e.g. waitress-serve --call hms:create_app (README, Disaster recovery).")
