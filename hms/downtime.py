"""Downtime view and snapshot (plan phase 56b): what the wards need to keep caring for patients when the system is
down – for every inpatient and open ER visit: where they are, allergies, isolation, active medicines, diagnoses,
the last vitals and recent results.

- **Downtime View** (menu `downtime` view / print; granted on upgrade to Vitals and EMR users): the same sheet on
  screen, by station or the ER, read-only; *Print* and *Download snapshot* (one self-contained HTML file, no links
  or scripts needed) are audited.
- **Scheduled snapshot:** `flask --app hms downtime-export [--to <folder>]` writes `downtime-YYYYMMDD-HHMM.html`
  (default folder `DOWNTIME_DIR`, else `instance/downtime`, where the `downtime_files` retention rule deletes old
  ones; a `--to` folder is not cleaned). Run it every hour
  or so from the server's task scheduler and copy the folder to a ward PC – a page served by the system is no use
  when the system is down. **The file holds patient data:** keep it on hospital machines only.

*Diagnoses* are the visit's recorded diagnoses (there is no separate problem list); *results* are authorised lab /
imaging results of the last 72 hours."""
from contextlib import nullcontext
import os
from datetime import datetime

import click
from flask import Blueprint, Response, current_app, render_template, request

from .db import audit, get_db
from .modules import requires

bp = Blueprint("downtime", __name__, url_prefix="/downtime")
RESULT_HOURS = 72


def _patients(db, station=""):
    """[(where, encounter_id, patient_id, admitted_at, doctor, encounter_no, station)] in hospital now."""
    from .ipd import inpatients
    out = []
    if station != "ER":
        for a in inpatients(db):
            if station and str(a["station_id"]) != station:
                continue
            where = " · ".join(x for x in (a["station"], a["ward"], f"bed {a['bed_no']}" if a["bed_no"] else "no bed yet") if x)
            out.append({"where": where, "station": a["station"] or "", "eid": a["encounter_id"], "pid": a["patient_id"],
                        "since": a["admitted_at"], "doctor": a["doctor_name"], "kind": "IP"})
    if station in ("", "ER"):
        for e in db.execute("""SELECT e.id, e.patient_id, e.encounter_at, e.er_bay, d.full_name AS doctor_name FROM encounters e
                               JOIN doctors d ON d.id = e.doctor_id JOIN patients p ON p.id = e.patient_id
                               WHERE e.encounter_type = 'ER' AND e.status = 'Open' AND p.deleted = 0
                               ORDER BY e.encounter_at"""):
            out.append({"where": "ER" + (f" · {e['er_bay']}" if e["er_bay"] else ""), "station": "ER", "eid": e["id"],
                        "pid": e["patient_id"], "since": e["encounter_at"], "doctor": e["doctor_name"], "kind": "ER"})
    return out


def snapshot(db, station=""):
    """One entry per patient in hospital, with everything the sheet shows."""
    from .allergies import patient_allergies
    from .nursing import latest_vitals
    rows = _patients(db, station)
    vitals = latest_vitals(db, [r["eid"] for r in rows])
    out = []
    for r in rows:
        p = db.execute("SELECT * FROM patients WHERE id = ?", (r["pid"],)).fetchone()
        enc = db.execute("SELECT encounter_no FROM encounters WHERE id = ?", (r["eid"],)).fetchone()
        allergies = []
        for a in patient_allergies(db, r["pid"]):
            reactions = db.execute("SELECT reaction FROM allergy_reactions WHERE allergy_id = ? ORDER BY id", (a["id"],)).fetchall()
            allergies.append({"allergen": a["allergen"], "type": a["allergen_type"], "severity": a["severity"],
                              "reactions": ", ".join(x["reaction"] for x in reactions)})
        isolation = db.execute("SELECT kind, reason FROM patient_isolations WHERE patient_id = ? AND ended_at IS NULL",
                               (r["pid"],)).fetchall()
        dx = db.execute("""SELECT code, description, dx_type, certainty FROM encounter_diagnoses WHERE encounter_id = ?
                           ORDER BY dx_type != 'Primary', sort_order, id""", (r["eid"],)).fetchall()
        meds = db.execute("""SELECT drug, dose, route, frequency, instructions, start_date FROM medications
                             WHERE encounter_id = ? AND deleted = 0 AND status = 'Active' ORDER BY created_at, id""",
                          (r["eid"],)).fetchall()
        results = []
        for x in db.execute("""SELECT r.id, r.authorised_at, r.impression, r.findings, o.service_name FROM diag_results r
                               JOIN service_orders o ON o.id = r.order_id
                               WHERE o.patient_id = ? AND r.status = 'Authorised'
                               AND r.authorised_at >= datetime('now', 'localtime', ?)
                               ORDER BY r.authorised_at DESC LIMIT 12""", (r["pid"], f"-{RESULT_HOURS} hours")):
            vals = db.execute("SELECT name, value, unit, flag FROM diag_result_values WHERE result_id = ? ORDER BY sort_order, id",
                              (x["id"],)).fetchall()
            flagged = [f"{v['name']} {v['value']}{(' ' + v['unit']) if v['unit'] else ''} {v['flag']}" for v in vals if v["flag"]]
            text = ", ".join(flagged) if flagged else ("within normal limits" if vals else (x["impression"] or x["findings"] or "reported"))
            results.append({"at": x["authorised_at"], "name": x["service_name"], "text": text, "flagged": bool(flagged)})
        v = vitals.get(r["eid"])
        vit = None
        if v:
            vit = {"at": v["recorded_at"], "text": ", ".join(
                f"{i['short']} {i['value']}{(' ' + i['unit']) if i.get('unit') else ''}" for i in v["shown"] if i["code"] != "height_cm")}
        out.append({**r, "p": p, "encounter_no": enc["encounter_no"] if enc else "", "allergies": allergies,
                    "nka": p["allergy_status"] == "NKA", "isolation": isolation, "dx": dx, "meds": meds,
                    "results": results, "vitals": vit})
    return out


def _stations(db):
    return db.execute("SELECT id, name FROM ip_stations ORDER BY name").fetchall()


@bp.route("/")
@requires("downtime", "view")
def index():
    db = get_db()
    station = request.args.get("station", "")
    audit("view", "downtime", None, station or "all")  # every inpatient's data on one page: logged like a record view
    db.commit()
    return render_template("downtime/index.html", items=snapshot(db, station), stations=_stations(db), station=station,
                           now=datetime.now(), RESULT_HOURS=RESULT_HOURS)


def render_sheet(db, station="", live=False):
    return render_template("downtime/sheet.html", items=snapshot(db, station), now=datetime.now(), live=live,
                           RESULT_HOURS=RESULT_HOURS,
                           scope=("ER" if station == "ER" else next((s["name"] for s in _stations(db) if str(s["id"]) == station),
                                                                   "Whole hospital")))


@bp.route("/print")
@requires("downtime", "print")
def print_view():
    db = get_db()
    station = request.args.get("station", "")
    audit("print", "downtime", None, station or "all")
    db.commit()
    return render_sheet(db, station, live=True)


@bp.route("/snapshot")
@requires("downtime", "print")
def download():
    db = get_db()
    station = request.args.get("station", "")
    audit("downtime_snapshot", "downtime", None, station or "all")
    db.commit()
    name = f"downtime-{datetime.now():%Y%m%d-%H%M}.html"
    return Response(render_sheet(db, station), mimetype="text/html",
                    headers={"Content-Disposition": f"attachment; filename={name}"})


def export(folder=None):
    """One file per open facility; returns the first path (see `exports`)."""
    return exports(folder)[0]


def exports(folder=None):
    """Write the snapshot to `folder` (default instance/downtime), one file per open facility (E2 rule 21); returns the paths."""
    from .retention import downtime_folder
    from .sites import one_facility
    folder = folder or downtime_folder()
    os.makedirs(folder, exist_ok=True)
    paths, stamp = [], f"{datetime.now():%Y%m%d-%H%M}"
    with current_app.test_request_context("/downtime/"):
        db = get_db()
        places = db.execute("SELECT id, code, name, name_ar FROM facilities WHERE active = 1 ORDER BY id").fetchall()
        for f in places:
            path = os.path.join(folder, f"downtime-{stamp}{'-' + f['code'] if len(places) > 1 else ''}.html")
            with one_facility(db, f) if len(places) > 1 else nullcontext():
                html = render_sheet(db)
            with open(path, "w", encoding="utf-8") as out:
                out.write(html)
            paths.append(path)
    return paths


def register_cli(app):
    @app.cli.command("downtime-export")
    @click.option("--to", "folder", default=None, help="Folder for the snapshot (default instance/downtime).")
    def downtime_export_command(folder):
        """Write a self-contained downtime snapshot (inpatients and ER: allergies, medicines, diagnoses, results)."""
        for path in exports(folder):
            audit("downtime_snapshot", "downtime", None, os.path.basename(path))
            click.echo(f"Downtime snapshot written: {path}")
        get_db().commit()
