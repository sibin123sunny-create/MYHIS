"""Dental chart (EMR → 🦷 Dental). Teeth use FDI two-digit numbering: permanent 11–18, 21–28, 31–38, 41–48; primary
(deciduous) 51–55, 61–65, 71–75, 81–85. The doctor ticks one tooth, several, or uses Full mouth / Upper / Lower arch /
quadrant, then records for that selection a diagnosis (Master → Dental Setup: caries, pulpitis, missing tooth, …)
and / or a treatment (scaling, filling, root canal, crown, extraction, implant, …), optionally with surfaces
(M mesial, O occlusal / I incisal, D distal, B buccal / labial, L lingual / palatal).

Treatments are *planned* (the plan shows an estimate from the visit's price list) and marked *done* on an open visit:
that places the treatment's service (Service Master, category Dental) as an order on the visit – qty = number of
teeth for per-tooth treatments, else 1 – which the front office bills like any order (inpatients: the IP account).
A done extraction shows the tooth as missing. Diagnoses stay Active until resolved. Entries keep the names and the
teeth they were saved with. Treatments marked *lab work* (crown, bridge, denture, …) can be sent to the Dental Lab."""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .errors import RuleError
from .modules import require, requires

bp = Blueprint("dental", __name__, url_prefix="/dental")
master = Blueprint("dentalmaster", __name__, url_prefix="/master/dental")

UPPER = [18, 17, 16, 15, 14, 13, 12, 11, 21, 22, 23, 24, 25, 26, 27, 28]
LOWER = [48, 47, 46, 45, 44, 43, 42, 41, 31, 32, 33, 34, 35, 36, 37, 38]
UPPER_P = [55, 54, 53, 52, 51, 61, 62, 63, 64, 65]
LOWER_P = [85, 84, 83, 82, 81, 71, 72, 73, 74, 75]
PERMANENT = set(UPPER + LOWER)
PRIMARY = set(UPPER_P + LOWER_P)
SURFACES = {"M": "Mesial", "O": "Occlusal / incisal", "D": "Distal", "B": "Buccal / labial", "L": "Lingual / palatal"}
QUICK = {"Full mouth": UPPER + LOWER, "Upper arch": UPPER, "Lower arch": LOWER,
         "Q1": [t for t in UPPER if t < 20], "Q2": [t for t in UPPER if t > 20],
         "Q3": [t for t in LOWER if t < 40], "Q4": [t for t in LOWER if t > 40],
         "Primary – full": UPPER_P + LOWER_P}

SEED_DIAGNOSES = [("Dental caries", "K02.9"), ("Deep caries", "K02.5"), ("Pulpitis", "K04.0"),
                  ("Periapical abscess", "K04.7"), ("Fractured tooth", "S02.5"), ("Missing tooth", "K08.1"),
                  ("Impacted tooth", "K01.1"), ("Gingivitis", "K05.1"), ("Chronic periodontitis", "K05.3"),
                  ("Calculus / stains", "K03.6"), ("Tooth mobility", "K08.8"), ("Attrition / abrasion", "K03.0"),
                  ("Malocclusion", "K07.4"), ("Root stump", "K08.3"), ("Sensitivity", "K03.8")]
# name, service code, price, per tooth, lab work, marks the tooth missing when done
SEED_TREATMENTS = [("Oral prophylaxis (scaling & polishing)", "D001", 1500, 0, 0, 0),
                   ("Composite filling", "D002", 1200, 1, 0, 0), ("GIC filling", "D003", 800, 1, 0, 0),
                   ("Root canal treatment", "D004", 5000, 1, 0, 0), ("Extraction", "D005", 800, 1, 0, 1),
                   ("Surgical extraction", "D006", 3000, 1, 0, 1), ("Crown – PFM", "D007", 5500, 1, 1, 0),
                   ("Crown – zirconia", "D008", 12000, 1, 1, 0), ("Bridge unit", "D009", 5500, 1, 1, 0),
                   ("Complete denture", "D010", 18000, 0, 1, 0), ("Removable partial denture", "D011", 9000, 0, 1, 0),
                   ("Veneer", "D012", 9000, 1, 1, 0), ("Dental implant", "D013", 35000, 1, 1, 0),
                   ("Pit & fissure sealant", "D014", 600, 1, 0, 0), ("Night guard", "D015", 4000, 0, 1, 0),
                   ("Orthodontic treatment (fixed)", "D016", 45000, 0, 1, 0)]


def seed(db):
    """Dental services (Service Master category Dental), diagnoses and treatments, when missing."""
    if not db.execute("SELECT 1 FROM service_categories WHERE name = 'Dental'").fetchone():
        dep = db.execute("SELECT id FROM departments WHERE name = 'Dental'").fetchone()
        dep_id = dep["id"] if dep else db.execute("INSERT INTO departments (name) VALUES ('Dental')").lastrowid
        order = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM service_categories").fetchone()[0]
        cid = db.execute("INSERT INTO service_categories (name, code, department_id, sort_order) VALUES ('Dental', 'DEN', ?, ?)",
                         (dep_id, order)).lastrowid
        sid = db.execute("INSERT INTO service_subcategories (category_id, name, sort_order) VALUES (?, 'Dental procedures', 10)",
                         (cid,)).lastrowid
        for name, code, price, *_ in SEED_TREATMENTS:
            db.execute("""INSERT OR IGNORE INTO services (code, name, category_id, subcategory_id, price)
                          VALUES (?, ?, ?, ?, ?)""", (code, name, cid, sid, price))
    if not db.execute("SELECT 1 FROM dental_diagnoses LIMIT 1").fetchone():
        for i, (name, icd) in enumerate(SEED_DIAGNOSES, 1):
            db.execute("INSERT INTO dental_diagnoses (name, icd_code, sort_order) VALUES (?, ?, ?)", (name, icd, i * 10))
    if not db.execute("SELECT 1 FROM dental_treatments LIMIT 1").fetchone():
        for i, (name, code, _p, per_tooth, lab, missing) in enumerate(SEED_TREATMENTS, 1):
            svc = db.execute("SELECT id FROM services WHERE code = ?", (code,)).fetchone()
            db.execute("""INSERT INTO dental_treatments (name, service_id, per_tooth, lab_work, marks_missing, sort_order)
                          VALUES (?, ?, ?, ?, ?, ?)""", (name, svc["id"] if svc else None, per_tooth, lab, missing, i * 10))


def parse_teeth(values):
    """Valid FDI numbers from the form, ascending; RuleError for anything else."""
    teeth = []
    for v in values:
        v = str(v).strip()
        if not v:
            continue
        if not v.isdigit() or int(v) not in PERMANENT | PRIMARY:
            raise RuleError(f"{v} is not a tooth number (FDI).")
        if int(v) not in teeth:
            teeth.append(int(v))
    return sorted(teeth)


def scope_of(teeth):
    s = set(teeth)
    for name in ("Full mouth", "Upper arch", "Lower arch", "Primary – full"):
        if s == set(QUICK[name]):
            return name
    for q in ("Q1", "Q2", "Q3", "Q4"):
        if s == set(QUICK[q]):
            return f"Quadrant {q[1]}"
    return "Teeth"


def teeth_label(e):
    return e["scope"] if e["scope"] != "Teeth" else ", ".join(e["teeth"].split(","))


def entries(db, pid):
    return db.execute("""SELECT x.*, u.full_name AS by_name, du.full_name AS done_by_name, en.encounter_no,
                                o.order_no, o.bill_id
                         FROM dental_entries x LEFT JOIN users u ON u.id = x.created_by
                         LEFT JOIN users du ON du.id = x.done_by LEFT JOIN encounters en ON en.id = x.encounter_id
                         LEFT JOIN service_orders o ON o.id = x.service_order_id
                         WHERE x.patient_id = ? ORDER BY x.id""", (pid,)).fetchall()


def tooth_states(rows):
    """{tooth: {"dx": [...], "plan": [...], "done": [...], "missing": bool}} for the chart."""
    out = {}
    for e in rows:
        if e["status"] in ("Cancelled", "Resolved"):
            continue
        for t in (int(x) for x in e["teeth"].split(",") if x):
            st = out.setdefault(t, {"dx": [], "plan": [], "done": [], "missing": False})
            label = (e["diagnosis_name"] or e["treatment_name"]) + (f" ({e['surfaces']})" if e["surfaces"] else "")
            if e["kind"] == "Diagnosis":
                st["dx"].append(label)
                if e["diagnosis_name"] == "Missing tooth":
                    st["missing"] = True
            elif e["status"] == "Planned":
                st["plan"].append(label)
            else:
                st["done"].append(label)
                if e["marks_missing"]:
                    st["missing"] = True
    return out


def entry_count(pid):
    """Jinja (EMR rail): the patient's dental entries."""
    return get_db().execute("SELECT COUNT(*) FROM dental_entries WHERE patient_id = ? AND status != 'Cancelled'",
                            (pid,)).fetchone()[0]


def estimate(db, e, t, qty):
    """Price of a treatment for the visit's payer (price list or master)."""
    from . import price_lists
    if not t["service_id"]:
        return 0
    s = db.execute("SELECT * FROM services WHERE id = ?", (t["service_id"],)).fetchone()
    pl = price_lists.for_encounter(db, e) if e else None
    rate, _ = price_lists.service_price(db, pl, s)
    return round(rate * qty, 2)


def visit(db, pid, eid):
    """The visit the page works on: ?eid= (must be this patient's), else today's open one."""
    from .encounters import get_encounter
    if eid:
        e = get_encounter(eid)
        if e["patient_id"] != pid:
            abort(404)
        return e
    row = db.execute("""SELECT id FROM encounters WHERE patient_id = ? AND status = 'Open'
                        ORDER BY encounter_at DESC LIMIT 1""", (pid,)).fetchone()
    return get_encounter(row["id"]) if row else None


def _back(pid, eid, anchor=""):
    return redirect(url_for("dental.chart", pid=pid, eid=eid) + anchor)


@bp.route("/patient/<int:pid>")
@requires("emr_patients", "view")
def chart(pid):
    from .emr import chart_patient
    from .encounters import editable
    db = get_db()
    p = chart_patient(pid)
    e = visit(db, pid, request.args.get("eid", type=int))
    rows = entries(db, pid)
    plan = [r for r in rows if r["kind"] == "Treatment" and r["status"] == "Planned"]
    from .dental_lab import doctor_orders, lookups_for_form, TRYIN_RESULTS
    from .fields import lookups
    return render_template(
        "dental/chart.html", p=p, e=e, lab_orders=doctor_orders(db, pid), lab_form=lookups_for_form(),
        tryin_results=TRYIN_RESULTS, images=images(db, pid), image_types=lookups()["dental_image_type"], rows=rows, states=tooth_states(rows), plan=plan,
        plan_total=sum(r["estimate"] or 0 for r in plan), can_edit=e is not None and editable(e),
        upper=UPPER, lower=LOWER, upper_p=UPPER_P, lower_p=LOWER_P, quick=QUICK, surfaces=SURFACES,
        diagnoses=db.execute("SELECT * FROM dental_diagnoses WHERE active = 1 ORDER BY sort_order, name").fetchall(),
        treatments=db.execute("SELECT * FROM dental_treatments WHERE active = 1 ORDER BY sort_order, name").fetchall(),
        teeth_label=teeth_label, primary=request.args.get("primary") == "1")


def _open_visit(db, pid, eid):
    from .encounters import editable, EDIT_CLOSED
    e = visit(db, pid, eid)
    if e is None:
        raise RuleError("Open a visit for the patient first: dental entries are recorded on a visit.")
    if not editable(e):
        raise RuleError(EDIT_CLOSED)
    return e


@bp.route("/patient/<int:pid>/entry", methods=("POST",))
@requires("emr_patients", "consult")
def add_entry(pid):
    from .emr import chart_patient
    db = get_db()
    chart_patient(pid)
    f = request.form
    e = _open_visit(db, pid, f.get("eid", type=int))
    teeth = parse_teeth(f.getlist("tooth"))
    if not teeth:
        raise RuleError("Select the teeth (one, several, or a quick selection such as Full mouth).")
    surfaces = "".join(s for s in SURFACES if s in f.getlist("surface"))
    dx = db.execute("SELECT * FROM dental_diagnoses WHERE id = ? AND active = 1", (f.get("diagnosis_id", type=int),)).fetchone()
    tx = db.execute("SELECT * FROM dental_treatments WHERE id = ? AND active = 1", (f.get("treatment_id", type=int),)).fetchone()
    if dx is None and tx is None:
        raise RuleError("Choose a diagnosis, a treatment, or both.")
    common = {"patient_id": pid, "encounter_id": e["id"], "teeth": ",".join(map(str, teeth)), "scope": scope_of(teeth),
              "surfaces": surfaces or None, "notes": f.get("notes", "").strip()[:300] or None, "created_by": g.user["id"]}
    dx_id = None
    if dx:
        dx_id = db.execute("""INSERT INTO dental_entries (kind, diagnosis_id, diagnosis_name, status, patient_id, encounter_id,
                                  teeth, scope, surfaces, notes, created_by)
                              VALUES ('Diagnosis', ?, ?, 'Active', ?, ?, ?, ?, ?, ?, ?)""",
                           (dx["id"], dx["name"], *common.values())).lastrowid
        audit("create", "dental_entry", dx_id)
    if tx:
        qty = len(teeth) if tx["per_tooth"] else 1
        tid = db.execute("""INSERT INTO dental_entries (kind, treatment_id, treatment_name, per_tooth, lab_work, marks_missing,
                                status, qty, estimate, diagnosis_entry_id, patient_id, encounter_id, teeth, scope, surfaces,
                                notes, created_by)
                            VALUES ('Treatment', ?, ?, ?, ?, ?, 'Planned', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (tx["id"], tx["name"], tx["per_tooth"], tx["lab_work"], tx["marks_missing"], qty,
                          estimate(db, e, tx, qty), dx_id, *common.values())).lastrowid
        audit("create", "dental_entry", tid)
    db.commit()
    what = " and ".join(x for x in (dx and dx["name"], tx and f"{tx['name']} (planned)") if x)
    flash(f"{what} recorded for {scope_of(teeth) if scope_of(teeth) != 'Teeth' else 'teeth ' + ', '.join(map(str, teeth))}.",
          "success")
    return _back(pid, e["id"], "#entries")


def _entry(db, xid):
    x = db.execute("SELECT * FROM dental_entries WHERE id = ?", (xid,)).fetchone()
    if x is None:
        abort(404)
    from .emr import chart_patient
    chart_patient(x["patient_id"])
    return x


@bp.route("/entry/<int:xid>/done", methods=("POST",))
@requires("emr_patients", "consult")
def done(xid):
    """Treatment done today on the open visit: its service is ordered on the visit for billing."""
    from .ipd import can_order, post_orders
    from .orders import place_services
    db = get_db()
    x = _entry(db, xid)
    if x["kind"] != "Treatment" or x["status"] != "Planned":
        raise RuleError("Only a planned treatment can be marked done.")
    e = _open_visit(db, x["patient_id"], request.form.get("eid", type=int))
    ok, msg = can_order(db, e)
    if not ok:
        raise RuleError(msg)
    t = db.execute("SELECT * FROM dental_treatments WHERE id = ?", (x["treatment_id"],)).fetchone()
    order_id = None
    if t and t["service_id"]:
        teeth = teeth_label(x) + (f" ({x['surfaces']})" if x["surfaces"] else "")
        _no, placed, errors = place_services(db, e, [(t["service_id"], x["qty"], "Routine", f"Teeth: {teeth}")],
                                             repeat=True)
        if errors:
            raise RuleError(" ".join(errors))
        order_id = placed[0]
        if e["encounter_type"] == "IP":
            post_orders(db, e, placed)
    db.execute("""UPDATE dental_entries SET status = 'Done', done_at = datetime('now', 'localtime'), done_by = ?,
                  done_encounter_id = ?, service_order_id = ? WHERE id = ?""", (g.user["id"], e["id"], order_id, xid))
    audit("done", "dental_entry", xid)
    db.commit()
    flash(f"{x['treatment_name']} done" + (" and ordered for billing." if order_id else ".") +
          (" It needs lab work: send it to the Dental Lab below." if x["lab_work"] else ""), "success")
    return _back(x["patient_id"], e["id"], "#entries")


@bp.route("/entry/<int:xid>/close", methods=("POST",))
@requires("emr_patients", "consult")
def close(xid):
    """Resolve a diagnosis, or cancel a planned treatment (with a reason)."""
    db = get_db()
    x = _entry(db, xid)
    reason = request.form.get("reason", "").strip()[:200]
    if x["kind"] == "Diagnosis" and x["status"] == "Active":
        status = "Resolved"
    elif x["kind"] == "Treatment" and x["status"] == "Planned":
        if not reason:
            raise RuleError("Give the reason for cancelling the planned treatment.")
        status = "Cancelled"
    else:
        raise RuleError("This entry can no longer be changed.")
    db.execute("""UPDATE dental_entries SET status = ?, closed_reason = ?, closed_by = ?, closed_at = datetime('now', 'localtime')
                  WHERE id = ?""", (status, reason or None, g.user["id"], xid))
    audit(status.lower(), "dental_entry", xid)
    db.commit()
    flash(f"{x['diagnosis_name'] or x['treatment_name']} {status.lower()}.", "success")
    return _back(x["patient_id"], request.form.get("eid", type=int), "#entries")


@bp.route("/patient/<int:pid>/plan")
@requires("emr_patients", "print")
def plan_print(pid):
    from .emr import chart_patient
    db = get_db()
    p = chart_patient(pid)
    rows = [r for r in entries(db, pid) if r["kind"] == "Treatment" and r["status"] == "Planned"]
    audit("print_plan", "patient", pid)
    db.commit()
    return render_template("dental/plan_print.html", p=p, rows=rows, total=sum(r["estimate"] or 0 for r in rows),
                           teeth_label=teeth_label, dx=[r for r in entries(db, pid)
                                                        if r["kind"] == "Diagnosis" and r["status"] == "Active"])


# ---------------------------------------------------------------- Master → Dental Setup

@master.route("/", methods=("GET", "POST"))
@requires("dental_master", "view")
def setup():
    db = get_db()
    kind = request.values.get("kind", "diagnosis")
    rid = request.values.get("id", type=int)
    table = "dental_diagnoses" if kind == "diagnosis" else "dental_treatments"
    current = db.execute(f"SELECT * FROM {table} WHERE id = ?", (rid,)).fetchone() if rid else None
    if request.method == "POST":
        require("dental_master", "edit" if rid else "create")
        f = request.form
        data = {"name": f.get("name", "").strip()[:100], "active": 1 if f.get("active") else 0,
                "sort_order": f.get("sort_order", 0, type=int) or 0}
        if kind == "diagnosis":
            data["icd_code"] = f.get("icd_code", "").strip().upper()[:10] or None
        else:
            sid = f.get("service_id", type=int)
            if sid and not db.execute("SELECT 1 FROM services WHERE id = ?", (sid,)).fetchone():
                sid = None
            data.update(service_id=sid, per_tooth=1 if f.get("per_tooth") else 0, lab_work=1 if f.get("lab_work") else 0,
                        marks_missing=1 if f.get("marks_missing") else 0)
        if not data["name"]:
            flash("Name is required.", "error")
        elif db.execute(f"SELECT 1 FROM {table} WHERE lower(name) = lower(?) AND id != ?", (data["name"], rid or -1)).fetchone():
            flash("This name already exists.", "error")
        else:
            if rid:
                db.execute(f"UPDATE {table} SET {', '.join(k + ' = ?' for k in data)} WHERE id = ?", [*data.values(), rid])
            else:
                rid = db.execute(f"INSERT INTO {table} ({', '.join(data)}) VALUES ({', '.join('?' * len(data))})",
                                 list(data.values())).lastrowid
            audit("save", table[:-1], rid)
            db.commit()
            flash("Saved.", "success")
            return redirect(url_for("dentalmaster.setup", kind=kind))
    return render_template(
        "dental/setup.html", kind=kind, current=current or {"active": 1}, rid=rid,
        diagnoses=db.execute("SELECT * FROM dental_diagnoses ORDER BY active DESC, sort_order, name").fetchall(),
        treatments=db.execute("""SELECT t.*, s.code AS service_code, s.price FROM dental_treatments t
                                 LEFT JOIN services s ON s.id = t.service_id ORDER BY t.active DESC, t.sort_order, t.name""").fetchall(),
        services=db.execute("""SELECT v.id, v.code, v.name, c.name AS category FROM services v
                               JOIN service_categories c ON c.id = v.category_id WHERE v.active = 1
                               ORDER BY c.name = 'Dental' DESC, c.name, v.name""").fetchall())


# ---------------------------------------------------------------- periodontal chart

SITES = ["MB", "B", "DB", "DL", "L", "ML"]  # six sites per tooth: buccal side 1-3, lingual / palatal side 4-6


def _site_order(tooth, side):
    """Site numbers (1-6) left to right as the chart shows them: mesial faces the midline."""
    right = tooth // 10 in (1, 4)  # patient's right: shown on the left of the chart, mesial on the right
    b, l = [1, 2, 3], [6, 5, 4]    # MB B DB / ML L DL
    seq = b if side == "B" else l
    return list(reversed(seq)) if right else seq


def perio_rows(db, exam_id):
    return {r["tooth"]: r for r in db.execute("SELECT * FROM perio_teeth WHERE exam_id = ?", (exam_id,))}


def perio_summary(rows):
    """Per-exam figures: sites measured, mean PD / CAL, % bleeding and plaque, deep sites, mobile / furcation teeth."""
    pd, cal, bop, plaque, sites = [], [], 0, 0, 0
    for r in rows.values():
        for i in range(1, 7):
            p = r[f"pd{i}"]
            if p is None:
                continue
            sites += 1
            pd.append(p)
            cal.append(p + (r[f"gm{i}"] or 0))
            bop += (r["bop"] or "000000")[i - 1] == "1"
            plaque += (r["plaque"] or "000000")[i - 1] == "1"
    if not sites:
        return None
    return {"sites": sites, "teeth": len(rows), "mean_pd": round(sum(pd) / sites, 1), "mean_cal": round(sum(cal) / sites, 1),
            "bop_pct": round(100 * bop / sites), "plaque_pct": round(100 * plaque / sites),
            "pd4": sum(1 for p in pd if p >= 4), "pd6": sum(1 for p in pd if p >= 6),
            "mobile": sum(1 for r in rows.values() if (r["mobility"] or 0) > 0),
            "furcation": sum(1 for r in rows.values() if (r["furcation"] or 0) > 0)}


def _int(f, key, lo, hi, label):
    raw = (f.get(key) or "").strip()
    if not raw:
        return None
    if not raw.lstrip("-").isdigit() or not lo <= int(raw) <= hi:
        raise RuleError(f"{label}: enter a whole number from {lo} to {hi}.")
    return int(raw)


@bp.route("/patient/<int:pid>/perio", methods=("GET", "POST"))
@requires("emr_patients", "view")
def perio(pid):
    """Periodontal chart: probing depth and gingival margin at six sites per tooth (CAL = PD + GM), bleeding on
    probing, plaque, mobility and furcation. Each exam is kept; the latest is compared with the one before."""
    from .emr import chart_patient
    from .encounters import editable
    db = get_db()
    p = chart_patient(pid)
    e = visit(db, pid, request.values.get("eid", type=int))
    missing = {t for t, st in tooth_states(entries(db, pid)).items() if st["missing"]}
    if request.method == "POST":
        require("emr_patients", "consult")
        e = _open_visit(db, pid, request.form.get("eid", type=int))
        f = request.form
        teeth = []
        for t in UPPER + LOWER:
            if t in missing:
                continue
            row = {"tooth": t, "mobility": _int(f, f"mob_{t}", 0, 3, f"Tooth {t} mobility"),
                   "furcation": _int(f, f"fur_{t}", 0, 3, f"Tooth {t} furcation")}
            for i in range(1, 7):
                row[f"pd{i}"] = _int(f, f"pd_{t}_{i}", 0, 15, f"Tooth {t} {SITES[i - 1]} probing depth")
                row[f"gm{i}"] = _int(f, f"gm_{t}_{i}", -5, 15, f"Tooth {t} {SITES[i - 1]} gingival margin")
            row["bop"] = "".join("1" if f.get(f"bop_{t}_{i}") else "0" for i in range(1, 7))
            row["plaque"] = "".join("1" if f.get(f"pl_{t}_{i}") else "0" for i in range(1, 7))
            if any(row[f"pd{i}"] is not None for i in range(1, 7)) or row["mobility"] or row["furcation"] \
                    or "1" in row["bop"] + row["plaque"]:
                teeth.append(row)
        if not teeth:
            raise RuleError("Enter the measurements of at least one tooth.")
        xid = db.execute("""INSERT INTO perio_exams (patient_id, encounter_id, notes, created_by) VALUES (?, ?, ?, ?)""",
                         (pid, e["id"], f.get("notes", "").strip()[:500] or None, g.user["id"])).lastrowid
        for row in teeth:
            db.execute(f"""INSERT INTO perio_teeth (exam_id, {', '.join(row)}) VALUES (?, {', '.join('?' * len(row))})""",
                       [xid, *row.values()])
        audit("create", "perio_exam", xid)
        db.commit()
        s = perio_summary(perio_rows(db, xid))
        flash(f"Periodontal chart saved: {len(teeth)} teeth" + (f", mean PD {s['mean_pd']} mm, bleeding {s['bop_pct']} %."
                                                                 if s else "."), "success")
        return redirect(url_for("dental.perio", pid=pid, eid=e["id"], exam=xid))
    exams = db.execute("""SELECT x.*, u.full_name AS by_name, en.encounter_no FROM perio_exams x
                          LEFT JOIN users u ON u.id = x.created_by LEFT JOIN encounters en ON en.id = x.encounter_id
                          WHERE x.patient_id = ? ORDER BY x.id DESC""", (pid,)).fetchall()
    for_summary = [{"x": x, "s": perio_summary(perio_rows(db, x["id"]))} for x in exams]
    shown_id = request.args.get("exam", type=int) or (exams[0]["id"] if exams else None)
    shown = next((x for x in exams if x["id"] == shown_id), None)
    rows = perio_rows(db, shown["id"]) if shown else {}
    idx = [x["id"] for x in exams].index(shown["id"]) if shown else None
    prev = exams[idx + 1] if shown and idx + 1 < len(exams) else None
    return render_template("dental/perio.html", p=p, e=e, can_edit=e is not None and editable(e), upper=UPPER, lower=LOWER,
                           missing=missing, sites=SITES, order=_site_order, exams=for_summary, shown=shown, rows=rows,
                           summary=perio_summary(rows) if shown else None,
                           prev_summary=perio_summary(perio_rows(db, prev["id"])) if prev else None, prev=prev,
                           new=request.args.get("new") == "1" or not exams)


# ---------------------------------------------------------------- dental images (X-rays, photos)

IMAGE_EXT = {"jpg", "jpeg", "png", "webp"}
FILE_EXT = IMAGE_EXT | {"pdf"}


@bp.route("/patient/<int:pid>/images", methods=("POST",))
@requires("emr_patients", "consult")
def add_image(pid):
    """Attach an X-ray (IOPA, bitewing, OPG, CBCT report) or a clinical photo to the patient, optionally for teeth."""
    import os
    import secrets
    from flask import current_app
    from .emr import chart_patient
    from .fields import lookups
    db = get_db()
    chart_patient(pid)
    f = request.form
    e = _open_visit(db, pid, f.get("eid", type=int))
    kind = f.get("kind", "")
    if kind not in lookups()["dental_image_type"]:
        raise RuleError("Choose the image type (IOPA, bitewing, OPG, photo …).")
    typed = [x for x in f.get("teeth", "").replace(" ", "").split(",") if x]
    teeth = parse_teeth(typed) if typed else []
    try:
        taken = date.fromisoformat(f.get("taken_on") or date.today().isoformat())
    except ValueError:
        raise RuleError("Enter a valid date taken.")
    if taken > date.today():
        raise RuleError("The date taken cannot be in the future.")
    up = request.files.get("file")
    if not up or not up.filename:
        raise RuleError("Choose the image file.")
    from .uploads import check
    ext, why = check(up, FILE_EXT)
    if why:
        raise RuleError("Images must be JPG, PNG or WEBP (or a PDF report). DICOM files need a PACS viewer.")
    name = f"dental-{pid}-{secrets.token_hex(8)}.{ext}"
    up.save(os.path.join(current_app.config["UPLOAD_DIR"], name))
    pacs = (f.get("pacs_url") or "").strip()[:500] or None
    if pacs and not pacs.startswith(("http://", "https://")):
        raise RuleError("The PACS link must start with http:// or https://.")
    iid = db.execute("""INSERT INTO dental_images (patient_id, encounter_id, kind, teeth, taken_on, notes, file, original_name,
                                                 uploaded_by, pacs_url) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (pid, e["id"], kind, ",".join(map(str, teeth)) or None, taken.isoformat(),
                      f.get("notes", "").strip()[:300] or None, name, os.path.basename(up.filename)[:120],
                      g.user["id"], pacs)).lastrowid
    audit("upload", "dental_image", iid)
    db.commit()
    flash(f"{kind} added" + (f" for teeth {', '.join(map(str, teeth))}." if teeth else "."), "success")
    return _back(pid, e["id"], "#images")


def _image(db, iid):
    from .emr import chart_patient
    im = db.execute("SELECT * FROM dental_images WHERE id = ? AND deleted = 0", (iid,)).fetchone()
    if im is None:
        abort(404)
    chart_patient(im["patient_id"])
    return im


@bp.route("/image/<int:iid>")
@requires("emr_patients", "view")
def image(iid):
    import os
    from flask import current_app, send_from_directory
    im = _image(get_db(), iid)
    from .uploads import send
    return send(im["file"], FILE_EXT, download_name=im["original_name"] or im["file"])


@bp.route("/image/<int:iid>/delete", methods=("POST",))
@requires("emr_patients", "consult")
def delete_image(iid):
    """Entered in error: soft-deleted (Master → Deleted Records can restore it; the file stays)."""
    from .recycle import soft_delete
    db = get_db()
    im = _image(db, iid)
    soft_delete(db, "dental_image", iid)
    db.commit()
    flash(f"{im['kind']} removed (it can be restored from Deleted Records).", "success")
    return _back(im["patient_id"], request.form.get("eid", type=int), "#images")


def images(db, pid):
    return db.execute("""SELECT i.*, u.full_name AS by_name FROM dental_images i LEFT JOIN users u ON u.id = i.uploaded_by
                         WHERE i.patient_id = ? AND i.deleted = 0 ORDER BY i.taken_on DESC, i.id DESC""", (pid,)).fetchall()
