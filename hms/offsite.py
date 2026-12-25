"""Off-site copies of recovery bundles (plan phase 57b): every bundle (`dr.make_bundle`) is copied to each configured
target – a **folder** (a NAS share such as `\\\\nas\\hayah-dr`, or a SAN volume mounted as a drive) and / or
**S3-compatible object storage** (AWS S3, MinIO, Wasabi, a cloud provider's S3 API: endpoint and region are the
hospital's choice – data residency is its decision).

**Configured on the server only** (environment or app config), never on a web page: a page that could change the
destination would let a stolen administrator account send the whole database elsewhere.

- `HMS_BACKUP_FOLDERS` – folders separated by `;` (config `BACKUP_FOLDERS`, a list).
- `HMS_BACKUP_S3_ENDPOINT` (e.g. `https://s3.me-central-1.amazonaws.com`), `HMS_BACKUP_S3_BUCKET`,
  `HMS_BACKUP_S3_REGION`, `HMS_BACKUP_S3_ACCESS_KEY`, `HMS_BACKUP_S3_SECRET_KEY`, optional `HMS_BACKUP_S3_PREFIX`
  (default `hayah/`), `HMS_BACKUP_S3_SSE` (default `AES256`; empty for none), `HMS_BACKUP_S3_LOCK_MODE`
  (`COMPLIANCE` / `GOVERNANCE`) with `HMS_BACKUP_S3_LOCK_DAYS` (Object Lock retention), `HMS_BACKUP_S3_ADDRESSING`
  (`path` / `virtual`; default virtual for amazonaws.com, else path). Config `BACKUP_S3` (a dict of the same, lower
  case without the prefix) for tests.

**Copy:** folder – copied into `<name>.partial`, verified (`dr.verify_bundle`) and renamed; S3 – every file PUT under
`<prefix><bundle>/` signed with AWS Signature V4 (stdlib, payload hash from the manifest, `Content-MD5`, server-side
encryption, Object Lock headers when set), the ETag checked, `manifest.json` written **last** as the completion
marker and read back with HEAD. Each copy is a `dr_copies` row; bundles not yet copied to every target are retried on
the next run and never pruned from the bundle folder (`pending`).

**Ransomware:** the main server holds write access to these targets. Give it nothing more: S3 – a key allowed only
`s3:PutObject` (no delete, no list), versioning and Object Lock on the bucket, lifecycle rules for expiry (the app
never deletes cloud copies); NAS – snapshots on the NAS itself. The standby's pull (`dr-pull`) remains the copy the
main server can't touch.

**Restore from the cloud:** download a bundle folder with the provider's tool (`aws s3 cp --recursive`, `mc cp`,
`rclone`), then `flask --app hms dr-restore --bundle <folder>` verifies and restores it. A NAS folder can also be the
standby's `dr-pull --from`."""
import base64
import hashlib
import hmac
import json
import os
import shutil
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from flask import current_app

from . import dbapi
from .db import move_into_place

MAX_PUT = 5 * 1024 ** 3  # single PUT limit of S3


# ---------------------------------------------------------------- configuration

def s3_config():
    cfg = dict(current_app.config.get("BACKUP_S3") or {})
    for k in ("endpoint", "bucket", "region", "access_key", "secret_key", "prefix", "sse", "lock_mode", "lock_days",
              "addressing"):
        env = os.environ.get("HMS_BACKUP_S3_" + k.upper())
        if env is not None and k not in cfg:
            cfg[k] = env
    if not (cfg.get("endpoint") and cfg.get("bucket")):
        return None
    cfg.setdefault("region", "us-east-1")
    cfg.setdefault("prefix", "hayah/")
    cfg.setdefault("sse", "AES256")
    if not cfg.get("addressing"):
        cfg["addressing"] = "virtual" if "amazonaws.com" in cfg["endpoint"] else "path"
    return cfg


def targets():
    """[{id, kind, label, ...}] from config / environment."""
    out = []
    folders = current_app.config.get("BACKUP_FOLDERS")
    if folders is None:
        folders = [f.strip() for f in (os.environ.get("HMS_BACKUP_FOLDERS") or "").split(";") if f.strip()]
    for f in folders:
        out.append({"id": f"folder:{f}", "kind": "Folder", "label": f, "path": f})
    cfg = s3_config()
    if cfg:
        out.append({"id": f"s3:{cfg['bucket']}/{cfg['prefix']}", "kind": "S3",
                    "label": f"{cfg['endpoint']} · {cfg['bucket']}/{cfg['prefix']}", "cfg": cfg})
    return out


# ---------------------------------------------------------------- AWS Signature Version 4

def _sign(key, msg):
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def sigv4_headers(method, url, headers, payload_hash, access_key, secret_key, region, now=None, service="s3"):
    """Return headers with `x-amz-date`, `x-amz-content-sha256` and `Authorization` added (AWS Signature V4,
    header-based). `headers` must include `host`; every header given is signed."""
    now = now or datetime.now(timezone.utc)
    amz_date, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    parts = urllib.parse.urlsplit(url)
    h = {k.lower(): str(v).strip() for k, v in headers.items()}
    h["x-amz-date"] = amz_date
    h["x-amz-content-sha256"] = payload_hash
    query = sorted(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
    canonical_query = "&".join(f"{urllib.parse.quote(k, safe='-_.~')}={urllib.parse.quote(v, safe='-_.~')}" for k, v in query)
    signed = ";".join(sorted(h))
    canonical = "\n".join([method, parts.path or "/", canonical_query,  # the path is URI-encoded once already
                           "".join(f"{k}:{h[k]}\n" for k in sorted(h)), signed, payload_hash])
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = _sign(_sign(_sign(_sign(("AWS4" + secret_key).encode(), day), region), service), "aws4_request")
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    h["authorization"] = (f"AWS4-HMAC-SHA256 Credential={access_key}/{scope},SignedHeaders={signed},"
                          f"Signature={signature}")
    return h


def _object_url(cfg, key):
    ep = cfg["endpoint"].rstrip("/")
    quoted = urllib.parse.quote(key, safe="/-_.~")
    if cfg["addressing"] == "virtual":
        p = urllib.parse.urlsplit(ep)
        return f"{p.scheme}://{cfg['bucket']}.{p.netloc}/{quoted}"
    return f"{ep}/{cfg['bucket']}/{quoted}"


def _request(cfg, method, key, body_path=None, extra=None, payload_hash=None, size=0):
    url = _object_url(cfg, key)
    headers = {"host": urllib.parse.urlsplit(url).netloc, **(extra or {})}
    if body_path is not None:
        headers["content-length"] = str(size)
    h = sigv4_headers(method, url, headers, payload_hash or hashlib.sha256(b"").hexdigest(),
                      cfg["access_key"], cfg["secret_key"], cfg["region"])
    h.pop("host")  # urllib sets it (same value)
    f = open(body_path, "rb") if body_path is not None else None
    try:
        req = urllib.request.Request(url, data=f, method=method, headers=h)
        with urllib.request.urlopen(req, timeout=300) as resp:
            return resp.status, dict(resp.headers)
    except urllib.error.HTTPError as e:
        detail = e.read()[:300].decode("utf-8", "replace")
        raise RuntimeError(f"{method} {key}: HTTP {e.code} {detail}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"{method} {key}: {e.reason}") from None
    finally:
        if f:
            f.close()


def _md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h


def put_bundle_s3(folder, cfg):
    """Upload a bundle folder; manifest.json last, then checked with HEAD. Returns bytes sent."""
    from .dr import _read_json
    manifest = _read_json(os.path.join(folder, "manifest.json"))
    name = os.path.basename(folder.rstrip("/\\"))
    files = dict(manifest["files"])
    mpath = os.path.join(folder, "manifest.json")
    files["manifest.json"] = {"sha256": hashlib.sha256(open(mpath, "rb").read()).hexdigest(),
                              "size": os.path.getsize(mpath)}
    extra = {}
    if cfg.get("sse"):
        extra["x-amz-server-side-encryption"] = cfg["sse"]
    if cfg.get("lock_mode") and cfg.get("lock_days"):
        until = datetime.now(timezone.utc) + timedelta(days=int(cfg["lock_days"]))
        extra["x-amz-object-lock-mode"] = cfg["lock_mode"]
        extra["x-amz-object-lock-retain-until-date"] = until.strftime("%Y-%m-%dT%H:%M:%SZ")
    sent = 0
    for rel in sorted(k for k in files if k != "manifest.json") + ["manifest.json"]:
        info = files[rel]
        if info["size"] > MAX_PUT:
            raise RuntimeError(f"{rel} is larger than 5 GB, too large for one upload")
        path = os.path.join(folder, *rel.split("/"))
        md5 = _md5(path)
        h = {**extra, "content-md5": base64.b64encode(md5.digest()).decode(),
             "content-type": "application/octet-stream"}
        _status, resp = _request(cfg, "PUT", f"{cfg['prefix']}{name}/{rel}", path, h, info["sha256"], info["size"])
        etag = (resp.get("ETag") or resp.get("Etag") or "").strip('"')
        if cfg.get("sse") in ("", None, "AES256") and etag and etag != md5.hexdigest():
            raise RuntimeError(f"{rel}: the storage answered a different checksum ({etag})")
        sent += info["size"]
    _status, resp = _request(cfg, "HEAD", f"{cfg['prefix']}{name}/manifest.json")
    if int(resp.get("Content-Length") or -1) != files["manifest.json"]["size"]:
        raise RuntimeError("manifest.json could not be read back from the storage")
    return sent


# ---------------------------------------------------------------- folders

def copy_bundle_folder(folder, dest):
    """Copy a bundle into `dest` (NAS / SAN), verify the copy, rename it into place. Returns bytes copied."""
    from .dr import bundle_size, verify_bundle
    name = os.path.basename(folder.rstrip("/\\"))
    final = os.path.join(dest, name)
    if os.path.isdir(final):
        res = verify_bundle(final)
        if res["ok"]:
            return 0  # already there and good
        raise RuntimeError(f"{final} exists but fails verification: {'; '.join(res['errors'][:3])}")
    os.makedirs(dest, exist_ok=True)
    work = final + ".partial"
    shutil.rmtree(work, ignore_errors=True)
    try:
        shutil.copytree(folder, work)
        res = verify_bundle(work)
        if not res["ok"]:
            raise RuntimeError("the copy failed verification: " + "; ".join(res["errors"][:3]))
        move_into_place(work, final)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    return bundle_size(res["manifest"])


# ---------------------------------------------------------------- copying every bundle to every target

def copied(db):
    """{(bundle, target_id)} copied successfully."""
    return {(r[0], r[1]) for r in db.execute("SELECT bundle, target FROM dr_copies WHERE ok = 1")}


def pending(db, names=None):
    """Bundle names still missing on at least one target (all bundles in the folder by default)."""
    from .dr import bundles
    ts = targets()
    if not ts:
        return []
    done = copied(db)
    names = names if names is not None else [n for n, _m in bundles()]
    return sorted(n for n in names if any((n, t["id"]) not in done for t in ts))


def copy_pending(db):
    """Copy every bundle in the folder to every target it is missing on (oldest first). Returns
    {"copied": [(bundle, target)], "failed": [(bundle, target, error)]}; each attempt is a `dr_copies` row."""
    from .db import audit
    from .dr import bundle_folder, bundles
    out = {"copied": [], "failed": []}
    ts = targets()
    if not ts:
        return out
    done = copied(db)
    for name, manifest in sorted(bundles(), key=lambda x: x[0]):
        if manifest is None:
            continue
        folder = os.path.join(bundle_folder(), name)
        for t in ts:
            if (name, t["id"]) in done:
                continue
            dbapi.outside_call(db)
            try:
                n = copy_bundle_folder(folder, t["path"]) if t["kind"] == "Folder" else put_bundle_s3(folder, t["cfg"])
            except (OSError, RuntimeError, ValueError, KeyError) as e:
                db.execute("INSERT INTO dr_copies (bundle, target, ok, error) VALUES (?, ?, 0, ?)",
                           (name, t["id"], str(e)[:500]))
                out["failed"].append((name, t["label"], str(e)))
            else:
                db.execute("INSERT INTO dr_copies (bundle, target, ok, bytes) VALUES (?, ?, 1, ?)", (name, t["id"], n))
                out["copied"].append((name, t["label"]))
            db.commit()
    if out["copied"] or out["failed"]:
        audit("dr_copy", "dr", None, json.dumps({"copied": len(out["copied"]), "failed": len(out["failed"])}))
        db.commit()
    return out


def status(db):
    """Per target: last success, last attempt / error, bundles pending."""
    from .dr import bundles
    names = [n for n, _m in bundles()]
    done = copied(db)
    rows = []
    for t in targets():
        last_ok = db.execute("SELECT MAX(copied_at) FROM dr_copies WHERE target = ? AND ok = 1", (t["id"],)).fetchone()[0]
        last = db.execute("SELECT * FROM dr_copies WHERE target = ? ORDER BY id DESC LIMIT 1", (t["id"],)).fetchone()
        rows.append({**t, "last_ok": last_ok, "last": last,
                     "pending": sum(1 for n in names if (n, t["id"]) not in done)})
    return rows
