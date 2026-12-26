"""Background job worker (plan phase 57b): scheduled jobs run by `flask --app hms worker` (a long-running process, as
a Windows service or with Task Scheduler at start-up; `--once` runs what is due and stops, for Task Scheduler every
few minutes).

`scheduled_jobs` holds one row per job in `JOBS` (seeded; interval and on / off editable on User Management →
*Scheduled Jobs*, menu `jobs` view / run / edit, granted by hand). A job is due when `next_run_at` has passed; the
worker claims it by setting a lease (`lease_until`) in one UPDATE that only succeeds when no lease is current, so two
workers never run the same job. Each run is a `job_runs` row; after a failure the job is tried again after
`RETRY_MINUTES` (or its interval when shorter). The worker writes a heartbeat (`job_worker`): the page warns when
it hasn't been seen for `WORKER_STALE_MIN` minutes – then nothing scheduled runs.

Jobs:
- `dr_bundle` – a recovery bundle (`dr.run_bundle`) and its copies to every off-site target (`offsite.copy_pending`,
  which also retries bundles missed earlier); default every `HMS_DR_INTERVAL_HOURS` (1 h). Fails when a copy fails.
- `downtime_export` – the whole-hospital downtime sheet (`downtime.export`), hourly.
- `hl7_send` – HL7 v2 messages from the outbox to the integration engine (`hl7.send_pending`), every minute; a run
  with nothing to send leaves no `job_runs` row. Runs are kept `RUNS_KEPT_DAYS` (90).

The retention job is destructive and is never scheduled here (Data Retention page or `retention-run --apply`)."""
import os
import socket
import time
from datetime import datetime, timedelta

import click
from flask import Blueprint, current_app, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import requires

bp = Blueprint("jobs", __name__, url_prefix="/admin/jobs")

FMT = "%Y-%m-%d %H:%M:%S"
LEASE_MINUTES = 60
RETRY_MINUTES = 15
WORKER_STALE_MIN = 5


def _job_dr_bundle(db):
    from . import dr, offsite
    folder, manifest = dr.run_bundle("Worker")
    msg = f"bundle {os.path.basename(folder)} ({dr.bundle_size(manifest) // 1024} KB)"
    out = offsite.copy_pending(get_db())
    if out["copied"]:
        msg += f"; {len(out['copied'])} copy(ies) made"
    if out["failed"]:
        raise RuntimeError(msg + "; copy failed: " + "; ".join(f"{t}: {e}" for _b, t, e in out["failed"][:3]))
    return msg


def _job_downtime(db):
    from . import downtime
    names = [os.path.basename(p) for p in downtime.exports()]
    for name in names:
        audit("downtime_snapshot", "downtime", None, name)
    get_db().commit()
    return ", ".join(names)


def _job_gl_post(db):
    from .gl_post import job
    return job(db)


def _job_hl7(db):
    from . import hl7
    if not hl7.channels():
        return None
    out = hl7.send_pending(db)
    if not any(out.values()):
        return None
    return f"sent {out['sent']}, to retry {out['error']}, failed {out['failed']}"


# key: (label, default minutes or callable, function(db) -> message, or None when there was nothing to do (no
# job_runs row then); raises on failure)
JOBS = {
    "dr_bundle": ("Recovery bundle and off-site copies", lambda: int(_interval_hours() * 60), _job_dr_bundle),
    "downtime_export": ("Downtime sheet", lambda: 60, _job_downtime),
    "hl7_send": ("HL7 messages to the integration engine", lambda: 1, _job_hl7),
    "gl_post": ("Ledger postings of new and changed documents", lambda: 60, _job_gl_post),
}
RUNS_KEPT_DAYS = 90


def _interval_hours():
    from .dr import interval_hours
    return interval_hours()


def now_str(now=None):
    return (now or datetime.now()).strftime(FMT)


def seed(db):
    for key, (label, minutes, _fn) in JOBS.items():
        db.execute("""INSERT OR IGNORE INTO scheduled_jobs (key, every_minutes, active, next_run_at)
                      VALUES (?, ?, 1, datetime('now', 'localtime'))""", (key, minutes()))


def jobs(db):
    rows = {r["key"]: r for r in db.execute("SELECT * FROM scheduled_jobs")}
    return [{"key": k, "label": JOBS[k][0], "row": rows.get(k)} for k in JOBS]


def claim(db, key, worker, now=None):
    """Take the job's lease if it is due and free; True when this worker may run it."""
    now = now or datetime.now()
    cur = db.execute("""UPDATE scheduled_jobs SET lease_until = ?, lease_by = ?
                        WHERE key = ? AND (lease_until IS NULL OR lease_until < ?)""",
                     (now_str(now + timedelta(minutes=LEASE_MINUTES)), worker, key, now_str(now)))
    db.commit()
    return cur.rowcount == 1


def run_job(db, key, worker, source="Worker", now=None):
    """Run one job that this worker has claimed; record the run, set the next time, release the lease.
    Returns (ok, message)."""
    now = now or datetime.now()
    row = db.execute("SELECT * FROM scheduled_jobs WHERE key = ?", (key,)).fetchone()
    started = now_str()
    try:
        message, ok = JOBS[key][2](db), True
    except Exception as e:  # a job must never stop the worker; the error is kept on the run
        db.rollback()
        message, ok = f"{type(e).__name__}: {e}", False
        current_app.logger.warning("job %s failed: %s", key, message)
    every = row["every_minutes"]
    nxt = now + timedelta(minutes=every if ok else min(every, RETRY_MINUTES))
    if message is None:
        message = "nothing to do"
    else:
        db.execute("""INSERT INTO job_runs (job_key, started_at, finished_at, ok, message, source, worker)
                      VALUES (?, ?, ?, ?, ?, ?, ?)""", (key, started, now_str(), 1 if ok else 0, message[:1000], source, worker))
    db.execute("""UPDATE scheduled_jobs SET last_run_at = ?, last_ok = ?, last_message = ?, next_run_at = ?,
                  lease_until = NULL, lease_by = NULL WHERE key = ?""",
               (started, 1 if ok else 0, message[:1000], now_str(nxt), key))
    db.commit()
    return ok, message


def run_due(db, worker=None, now=None):
    """Run every active job whose time has come (claimed one by one). Returns [(key, ok, message)]."""
    now = now or datetime.now()
    worker = worker or f"{socket.gethostname()}:{os.getpid()}"
    heartbeat(db, worker, now)
    out = []
    due = [r["key"] for r in db.execute("""SELECT key FROM scheduled_jobs WHERE active = 1 AND next_run_at <= ?
                                           ORDER BY next_run_at""", (now_str(now),)) if r["key"] in JOBS]
    for key in due:
        if claim(db, key, worker, now):
            ok, msg = run_job(db, key, worker, now=now)
            out.append((key, ok, msg))
    return out


def heartbeat(db, worker, now=None):
    db.execute("DELETE FROM job_runs WHERE started_at < ?", (now_str((now or datetime.now()) - timedelta(days=RUNS_KEPT_DAYS)),))
    db.execute("""INSERT INTO job_worker (id, last_seen, worker) VALUES (1, ?, ?)
                  ON CONFLICT(id) DO UPDATE SET last_seen = excluded.last_seen, worker = excluded.worker""",
               (now_str(now), worker))
    db.commit()


def worker_state(db):
    r = db.execute("SELECT * FROM job_worker WHERE id = 1").fetchone()
    if not r:
        return {"seen": None, "ok": False, "worker": None}
    age = (datetime.now() - datetime.strptime(r["last_seen"], FMT)).total_seconds() / 60
    return {"seen": r["last_seen"], "ok": age <= WORKER_STALE_MIN, "worker": r["worker"], "age_min": age}


# ---------------------------------------------------------------- page

@bp.route("/")
@requires("jobs", "view")
def index():
    db = get_db()
    runs = db.execute("SELECT * FROM job_runs ORDER BY id DESC LIMIT 30").fetchall()
    return render_template("jobs/index.html", jobs=jobs(db), runs=runs, worker=worker_state(db), JOBS=JOBS)


@bp.route("/save", methods=("POST",))
@requires("jobs", "edit")
def save():
    db = get_db()
    changed = []
    for j in jobs(db):
        k, row = j["key"], j["row"]
        try:
            every = int(request.form.get(f"every_{k}", row["every_minutes"]))
        except ValueError:
            every = 0
        if every < 1 or every > 7 * 24 * 60:
            flash(f"“{j['label']}”: enter an interval between 1 minute and 7 days.", "error")
            return redirect(url_for("jobs.index"))
        active = 1 if request.form.get(f"active_{k}") else 0
        if (every, active) != (row["every_minutes"], row["active"]):
            db.execute("UPDATE scheduled_jobs SET every_minutes = ?, active = ? WHERE key = ?", (every, active, k))
            changed.append(f"{k}: every {every} min, {'on' if active else 'off'}")
    if changed:
        audit("jobs_settings", "jobs", None, "; ".join(changed))
    db.commit()
    flash("Schedule saved." if changed else "Nothing changed.", "success" if changed else "warning")
    return redirect(url_for("jobs.index"))


@bp.route("/<key>/run", methods=("POST",))
@requires("jobs", "run")
def run_now(key):
    if key not in JOBS:
        return redirect(url_for("jobs.index"))
    db = get_db()
    db.commit()  # the job takes its own write locks
    worker = f"screen:{g.user['username']}"
    if not claim(db, key, worker):
        flash("The job is running right now (the worker has it). Try again when it has finished.", "warning")
        return redirect(url_for("jobs.index"))
    audit("job_run_now", "jobs", None, key)
    db.commit()
    ok, msg = run_job(db, key, worker, source="Screen")
    flash(f"{JOBS[key][0]}: {msg}", "success" if ok else "error")
    return redirect(url_for("jobs.index"))


# ---------------------------------------------------------------- command

def register_cli(app):
    @app.cli.command("worker")
    @click.option("--once", is_flag=True, help="Run the jobs that are due, then stop (for Task Scheduler).")
    @click.option("--poll", default=30, show_default=True, help="Seconds between checks.")
    def worker_command(once, poll):
        """Run scheduled jobs (recovery bundles and off-site copies, downtime sheet)."""
        worker = f"{socket.gethostname()}:{os.getpid()}"
        while True:
            with app.app_context():
                for key, ok, msg in run_due(get_db(), worker):
                    click.echo(f"{now_str()} {key}: {'ok' if ok else 'FAILED'} – {msg}")
            if once:
                break
            time.sleep(max(5, poll))
