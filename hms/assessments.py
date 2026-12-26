"""Nursing → Vital Templates: scored assessments.

A vital template (Master → Vital Templates) is a list of questions, each with answers that carry a
score. The nurse picks a template for a patient's encounter and chooses one answer per question;
the total score falls into one of the template's score bands, which gives the result (e.g. Morse
Fall Scale 50 → "High risk") and its flag. Fall risk, pain, triage or any other score can be built
this way. The doctor sees the results on the EMR patient list and chart.

Questions and answers are copied into the assessment, so editing a template later doesn't change
what was recorded. An assessment entered in error is soft-deleted (restore from Deleted Records)."""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from . import site_masters
from .auth import safe_path
from .db import audit, get_db
from .modules import requires

bp = Blueprint("assessments", __name__, url_prefix="/nursing/templates")

FLAGS = {"": "Normal", "high": "Abnormal (amber)", "critical": "Critical (red)"}

# Example template, seeded once: Morse Fall Scale.
MORSE = ("Morse Fall Scale", "Fall risk of adult patients. 0–24 low, 25–44 moderate, 45 and above high risk.", [
    ("History of falling (immediate or within 3 months)", [("No", 0), ("Yes", 25)]),
    ("Secondary diagnosis (more than one medical diagnosis)", [("No", 0), ("Yes", 15)]),
    ("Ambulatory aid", [("None / bed rest / nurse assist", 0), ("Crutches / cane / walker", 15),
                        ("Holds on to furniture", 30)]),
    ("IV therapy / heparin lock", [("No", 0), ("Yes", 20)]),
    ("Gait", [("Normal / bed rest / wheelchair", 0), ("Weak", 10), ("Impaired", 20)]),
    ("Mental status", [("Oriented to own ability", 0), ("Overestimates or forgets limitations", 15)]),
], [(0, 24, "Low risk", ""), (25, 44, "Moderate risk", "high"), (45, None, "High risk", "critical")])


def seed_templates(db):
    if db.execute("SELECT 1 FROM vital_templates LIMIT 1").fetchone():
        return
    save_template(db, None, {"name": MORSE[0], "description": MORSE[1], "sort_order": 10, "active": 1},
                  [{"question": q, "answers": [{"answer": a, "score": s} for a, s in ans]} for q, ans in MORSE[2]],
                  [{"min_score": lo, "max_score": hi, "result": r, "flag": f} for lo, hi, r, f in MORSE[3]])


def save_template(db, tid, head, questions, bands):
    """Create or replace a template with its questions, answers and bands. Returns its id."""
    if tid:
        db.execute(f"UPDATE vital_templates SET {', '.join(k + ' = ?' for k in head)} WHERE id = ?",
                   [*head.values(), tid])
        db.execute("""DELETE FROM vital_template_answers WHERE question_id IN
                      (SELECT id FROM vital_template_questions WHERE template_id = ?)""", (tid,))
        db.execute("DELETE FROM vital_template_questions WHERE template_id = ?", (tid,))
        db.execute("DELETE FROM vital_template_bands WHERE template_id = ?", (tid,))
    else:
        tid = db.execute(f"INSERT INTO vital_templates ({', '.join(head)}) VALUES ({', '.join('?' * len(head))})",
                         list(head.values())).lastrowid
    for i, q in enumerate(questions, 1):
        qid = db.execute("INSERT INTO vital_template_questions (template_id, question, sort_order) VALUES (?, ?, ?)",
                         (tid, q["question"], i)).lastrowid
        db.executemany("INSERT INTO vital_template_answers (question_id, answer, score, sort_order) VALUES (?, ?, ?, ?)",
                       [(qid, a["answer"], a["score"], j) for j, a in enumerate(q["answers"], 1)])
    db.executemany("INSERT INTO vital_template_bands (template_id, min_score, max_score, result, flag) VALUES (?, ?, ?, ?, ?)",
                   [(tid, b["min_score"], b["max_score"], b["result"], b["flag"]) for b in bands])
    return tid


def load_template(db, tid):
    t = db.execute("SELECT * FROM vital_templates WHERE id = ?", (tid,)).fetchone()
    if t is None:
        return None
    t = dict(t)
    t["questions"] = [dict(q) for q in db.execute(
        "SELECT * FROM vital_template_questions WHERE template_id = ? ORDER BY sort_order, id", (tid,))]
    for q in t["questions"]:
        q["answers"] = [dict(a) for a in db.execute(
            "SELECT * FROM vital_template_answers WHERE question_id = ? ORDER BY sort_order, id", (q["id"],))]
    t["bands"] = [dict(b) for b in db.execute(
        "SELECT * FROM vital_template_bands WHERE template_id = ? ORDER BY COALESCE(min_score, -1e18), id", (tid,))]
    return t


def band_for(bands, total):
    for b in bands:
        if (b["min_score"] is None or total >= b["min_score"]) and (b["max_score"] is None or total <= b["max_score"]):
            return b
    return None


def score_text(x):
    return f"{x:g}" if x is not None else ""


@bp.app_template_filter("score")
def score_filter(x):
    return score_text(x)


ASSESS_SQL = """SELECT a.*, u.full_name AS recorded_by_name, e.encounter_no FROM assessments a
                LEFT JOIN users u ON u.id = a.recorded_by LEFT JOIN encounters e ON e.id = a.encounter_id"""


def with_answers(db, rows):
    out = [dict(r) for r in rows]
    for a in out:
        a["answers"] = db.execute("SELECT * FROM assessment_answers WHERE assessment_id = ? ORDER BY sort_order",
                                  (a["id"],)).fetchall()
    return out


def latest_assessments(db, encounter_ids):
    """{encounter_id: [latest assessment per template]} (for list badges)."""
    ids = [i for i in encounter_ids if i]
    if not ids:
        return {}
    rows = db.execute(f"""{ASSESS_SQL} WHERE a.encounter_id IN ({','.join('?' * len(ids))}) AND a.deleted = 0
                          ORDER BY a.recorded_at, a.id""", ids).fetchall()
    latest = {}
    for r in rows:
        latest.setdefault(r["encounter_id"], {})[r["template_name"]] = r
    return {eid: list(by_t.values()) for eid, by_t in latest.items()}


def patient_assessments(db, patient_id, limit=30):
    return with_answers(db, db.execute(f"""{ASSESS_SQL} WHERE a.patient_id = ? AND a.deleted = 0
                                           ORDER BY a.recorded_at DESC, a.id DESC LIMIT ?""",
                                       (patient_id, limit)).fetchall())


def active_templates(db, e=None):
    """The templates in force at the visit's location."""
    here = site_masters.current("vital_templates", "t", site_masters.place(db, e))
    return db.execute(f"SELECT t.* FROM vital_templates t WHERE t.active = 1 AND {here} ORDER BY t.sort_order, t.name").fetchall()


@bp.route("/")
@requires("nursing_assessments", "view")
def index():
    from .encounters import doctors_list
    from .nursing import day_encounters
    db = get_db()
    day = request.args.get("date", date.today().isoformat())
    doctor_id, encs = day_encounters(db, day, request.args.get("doctor_id", type=int))
    return render_template("nursing/templates_index.html", rows=encs, done=latest_assessments(db, [e["id"] for e in encs]),
                           templates=active_templates(db), day=day, doctor_id=doctor_id, doctors=doctors_list(),
                           is_today=day == date.today().isoformat())


@bp.route("/encounter/<int:eid>", methods=("GET", "POST"))
@requires("nursing_assessments", "view")
def record(eid):
    from .encounters import get_encounter
    from .modules import require
    e = get_encounter(eid)
    db = get_db()
    src = request.form if request.method == "POST" else request.args
    templates = active_templates(db, e)
    tid = src.get("template_id", type=int)
    t = load_template(db, tid) if tid in {x["id"] for x in templates} else None
    chosen = {}
    if request.method == "POST":
        require("nursing_assessments", "create")
        if e["status"] != "Open":
            flash("Templates can only be filled in while the encounter is open.", "error")
            return redirect(url_for("assessments.record", eid=eid))
        if t is None:
            flash("Choose a template.", "error")
            return redirect(url_for("assessments.record", eid=eid))
        picked, missing = [], []
        for q in t["questions"]:
            aid = request.form.get(f"q{q['id']}", type=int)
            ans = next((a for a in q["answers"] if a["id"] == aid), None)
            if ans is None:
                missing.append(q["question"])
            else:
                chosen[q["id"]] = aid
                picked.append((q, ans))
        if missing:
            flash(f"Answer every question ({len(missing)} not answered).", "error")
        else:
            total = sum(a["score"] for _q, a in picked)
            band = band_for(t["bands"], total)
            aid = db.execute("""INSERT INTO assessments (patient_id, encounter_id, template_id, template_name, total_score,
                                    result, flag, notes, recorded_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (e["patient_id"], eid, t["id"], t["name"], total, band["result"] if band else None,
                              band["flag"] if band else "", request.form.get("notes", "").strip()[:500] or None,
                              g.user["id"])).lastrowid
            db.executemany("INSERT INTO assessment_answers (assessment_id, sort_order, question, answer, score) VALUES (?, ?, ?, ?, ?)",
                           [(aid, i, q["question"], a["answer"], a["score"]) for i, (q, a) in enumerate(picked, 1)])
            audit("create", "assessment", aid)
            db.commit()
            msg = f"{t['name']} for {e['patient_name']}: score {score_text(total)}" + (f" – {band['result']}" if band else "") + "."
            if band and band["flag"] == "critical":
                msg += " Inform the doctor."
            flash(msg, "error" if band and band["flag"] == "critical" else "success")
            nxt = safe_path(request.form.get("next"))
            if nxt:
                return redirect(nxt)
            return redirect(url_for("assessments.record", eid=eid))
    return render_template("nursing/templates_record.html", e=e, t=t, templates=templates, chosen=chosen,
                           history=patient_assessments(db, e["patient_id"]), next_url=src.get("next", ""),
                           notes=request.form.get("notes", "") if request.method == "POST" else "")


@bp.route("/assessment/<int:aid>/delete", methods=("POST",))
@requires("nursing_assessments", "delete")
def delete(aid):
    from .encounters import get_encounter
    from .recycle import soft_delete
    db = get_db()
    a = db.execute("SELECT * FROM assessments WHERE id = ? AND deleted = 0", (aid,)).fetchone()
    if a is None:
        abort(404)
    if a["encounter_id"]:
        get_encounter(a["encounter_id"])  # scope check
    soft_delete(db, "assessment", aid)
    db.commit()
    flash("Assessment removed (entered in error). It can be restored from Master → Deleted Records.", "success")
    return redirect(url_for("assessments.record", eid=a["encounter_id"]) if a["encounter_id"] else url_for("assessments.index"))
