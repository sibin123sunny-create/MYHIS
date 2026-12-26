"""Clinical notes: templates from Master → Templates filled in for an encounter.

Doctor-side templates (EMR Doctor Template, Discharge Summary, Procedure Note) are filled in from the
EMR chart (*Notes* tab, EMR → Consult privilege); nurse-side ones (Nurses Notes, Consent Form) from
**Nursing → Nurses Notes**. The note copies the headings and layout that applied to the patient, so
later template changes don't change it.

- *Verification required*: the note is saved as *Pending verification* until another user with the
  Verify privilege verifies it; a verified note is locked.
- *CopyNote required*: the form offers to copy the patient's previous note of the same template.
- *Confidential* headings are shown only to the author and users with the Confidential privilege.
- The author can correct an unverified note while the encounter is open; a note entered in error is
  soft-deleted (restore from Master → Deleted Records)."""
import json
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .auth import safe_path
from .encounters import EDIT_CLOSED, editable
from .db import audit, get_db
from .form_templates import (DATE_RE, FILLED_IN, IMAGE_RE, MAX_IMAGE, TYPES, available, elements,
                             sanitize_html, structure_for)
from .modules import can, requires

bp = Blueprint("notes", __name__, url_prefix="/notes")

MENU = {"emr": "emr_patients", "nursing": "nursing_notes"}


def menu_for(template_type):
    return MENU[FILLED_IN.get(template_type, "emr")]


def can_fill(template_type):
    kind = FILLED_IN.get(template_type, "emr")
    return can("emr_patients", "consult") if kind == "emr" else can("nursing_notes", "create")


def can_view_notes():
    return can("emr_patients") or can("nursing_notes")


def sees_confidential(n):
    return n["recorded_by"] == g.user["id"] or can("emr_patients", "confidential") or can("nursing_notes", "confidential")


def can_verify(n):
    return n["status"] == "Pending verification" and n["recorded_by"] != g.user["id"] and \
        can(menu_for(n["template_type"]), "verify")


def can_correct(n, e):
    return n["status"] != "Verified" and n["recorded_by"] == g.user["id"] and e is not None and \
        editable(e) and can_fill(n["template_type"])


def can_delete(n):
    if n["status"] == "Verified":
        return False
    if FILLED_IN.get(n["template_type"]) == "nursing":
        return can("nursing_notes", "delete")
    return can("emr_patients", "consult")


NOTE_SQL = """SELECT n.*, u.full_name AS recorded_by_name, v.full_name AS verified_by_name, e.encounter_no
              FROM clinical_notes n LEFT JOIN users u ON u.id = n.recorded_by
              LEFT JOIN users v ON v.id = n.verified_by LEFT JOIN encounters e ON e.id = n.encounter_id"""


def patient_notes(db, patient_id, limit=100):
    return db.execute(f"{NOTE_SQL} WHERE n.patient_id = ? AND n.deleted = 0 ORDER BY n.recorded_at DESC, n.id DESC LIMIT ?",
                      (patient_id, limit)).fetchall()


def encounter_note_counts(db, eids):
    ids = [i for i in eids if i]
    if not ids:
        return {}
    rows = db.execute(f"""SELECT encounter_id, COUNT(*) AS n FROM clinical_notes WHERE deleted = 0
                          AND encounter_id IN ({','.join('?' * len(ids))}) GROUP BY encounter_id""", ids)
    return {r["encounter_id"]: r["n"] for r in rows}


def get_note(nid):
    """The note with its encounter (scope-checked for doctors)."""
    from .encounters import get_encounter
    n = get_db().execute(f"{NOTE_SQL} WHERE n.id = ? AND n.deleted = 0", (nid,)).fetchone()
    if n is None:
        abort(404)
    if not can_view_notes():
        abort(403)
    e = get_encounter(n["encounter_id"]) if n["encounter_id"] else None
    return n, e


def create_note(db, e, t, structure, vals):
    """Save a filled-in template note on the encounter: (note id, status)."""
    status = "Pending verification" if t["verification_required"] else "Saved"
    nid = db.execute("""INSERT INTO clinical_notes (patient_id, encounter_id, template_id, template_name,
                            template_type, claim_applicable, structure, vals, status, recorded_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (e["patient_id"], e["id"], t["id"], t["name"], t["template_type"], t["claim_applicable"],
                      json.dumps(structure), json.dumps(vals), status, g.user["id"])).lastrowid
    audit("create", "clinical_note", nid)
    return nid, status


def read_values(structure, f):
    """({element id: value}, missing labels) from the filled-in form."""
    vals, missing = {}, []
    for h in structure:
        for el in elements(h["layout"]):
            key, typ = f"v_{el['id']}", el["type"]
            if typ == "label":
                continue
            if typ == "checkbox":
                v = [o for o in f.getlist(key) if o in el["options"]]
            elif typ in ("radio", "combo"):
                v = f.get(key, "")
                v = v if v in el["options"] else ""
            elif typ in DATE_RE:
                v = f.get(key, "").strip()
                v = v if DATE_RE[typ].fullmatch(v) else ""
            elif typ == "image":
                v = f.get(key, "")
                v = v if len(v) <= MAX_IMAGE and IMAGE_RE.fullmatch(v) else ""
            elif typ == "richtext":
                v = sanitize_html(f.get(key, ""))
            elif typ == "abbreviation":
                v = f.get(key, "").strip()[:8000]
            else:
                v = f.get(key, "").strip()[:1000]
            if v:
                vals[el["id"]] = v
            elif el.get("required"):
                missing.append(f"{el['label']} ({h['heading']})")
    return vals, missing


def safe_next(url):
    return safe_path(url)


def kind_of_request():
    k = request.values.get("kind")
    if k in MENU:
        return k
    return "emr" if can("emr_patients", "consult") else "nursing"


@bp.route("/nursing")
@requires("nursing_notes", "view")
def nursing():
    from .encounters import doctors_list
    if request.args.get("view") == "ip":
        from .ipd import nursing_inpatients
        return nursing_inpatients("notes.nursing", "Nurses Notes")
    from .nursing import day_encounters
    db = get_db()
    day = request.args.get("date", date.today().isoformat())
    doctor_id, encs = day_encounters(db, day, request.args.get("doctor_id", type=int))
    return render_template("notes/nursing.html", rows=encs, counts=encounter_note_counts(db, [e["id"] for e in encs]),
                           day=day, doctor_id=doctor_id, doctors=doctors_list(),
                           is_today=day == date.today().isoformat())


FAMILY_OF = "(SELECT id FROM form_templates WHERE COALESCE(based_on_id, id) = ?)"  # the common template and its versions per location


@bp.route("/encounter/<int:eid>", methods=("GET", "POST"))
def fill(eid):
    """Write a new note on the encounter (kind=emr or nursing picks the templates offered)."""
    from .encounters import get_encounter
    if g.user is None:
        return redirect(url_for("auth.login", next=request.path))
    if not can_view_notes():
        abort(403)
    db = get_db()
    e = get_encounter(eid)
    kind = kind_of_request()
    src = request.form if request.method == "POST" else request.args
    next_url = safe_next(src.get("next", ""))
    templates = [t for t in available(db, kind, e) if can_fill(t["template_type"])]
    tid = src.get("template_id", type=int)
    t = next((x for x in templates if x["id"] == tid), None)
    structure, vals, copied = [], {}, None
    if t is not None:
        structure = structure_for(db, t, e["gender"], e["date_of_birth"])
        if t["copy_note"] and request.method == "GET" and request.args.get("copy"):
            copied = db.execute(f"{NOTE_SQL} WHERE n.patient_id = ? AND n.template_id IN {FAMILY_OF} AND n.deleted = 0 "
                                "ORDER BY n.recorded_at DESC, n.id DESC LIMIT 1", (e["patient_id"], t["based_on_id"] or t["id"])).fetchone()
            if copied:
                vals = json.loads(copied["vals"])
    if request.method == "POST":
        if not editable(e):
            flash("Notes can only be written while the visit is open. " + EDIT_CLOSED, "error")
        elif t is None:
            flash("Choose a template.", "error")
        elif not structure:
            flash("This template has no headings for this patient.", "error")
        else:
            vals, missing = read_values(structure, request.form)
            if missing:
                flash("Required: " + ", ".join(missing) + ".", "error")
            elif not vals:
                flash("The note is empty.", "error")
            else:
                nid, status = create_note(db, e, t, structure, vals)
                db.commit()
                flash(f"{t['name']} saved" + (" – waiting for verification." if status != "Saved" else "."), "success")
                return redirect(next_url or url_for("notes.view", nid=nid))
    previous = None
    if t is not None and t["copy_note"]:
        previous = db.execute("SELECT id, recorded_at FROM clinical_notes WHERE patient_id = ? "
                              f"AND template_id IN {FAMILY_OF} AND deleted = 0 ORDER BY recorded_at DESC, id DESC LIMIT 1",
                              (e["patient_id"], t["based_on_id"] or t["id"])).fetchone()
    return render_template("notes/fill.html", e=e, t=t, templates=templates, structure=structure, vals=vals,
                           kind=kind, next_url=next_url, previous=previous, copied=copied, types=TYPES,
                           notes=patient_notes(db, e["patient_id"], limit=20))


@bp.route("/<int:nid>")
def view(nid):
    if g.user is None:
        return redirect(url_for("auth.login", next=request.path))
    n, e = get_note(nid)
    return render_template("notes/view.html", n=n, e=e, structure=json.loads(n["structure"]),
                           vals=json.loads(n["vals"]), types=TYPES, show_conf=sees_confidential(n),
                           can_verify=can_verify(n), can_correct=can_correct(n, e), can_delete=can_delete(n),
                           next_url=safe_next(request.args.get("next", "")))


@bp.route("/<int:nid>/edit", methods=("GET", "POST"))
def correct(nid):
    if g.user is None:
        return redirect(url_for("auth.login", next=request.path))
    n, e = get_note(nid)
    if not can_correct(n, e):
        abort(403)
    structure = json.loads(n["structure"])
    vals = json.loads(n["vals"])
    if request.method == "POST":
        vals, missing = read_values(structure, request.form)
        if missing:
            flash("Required: " + ", ".join(missing) + ".", "error")
        elif not vals:
            flash("The note is empty.", "error")
        else:
            db = get_db()
            db.execute("UPDATE clinical_notes SET vals = ?, updated_at = datetime('now', 'localtime') WHERE id = ?",
                       (json.dumps(vals), nid))
            audit("update", "clinical_note", nid)
            db.commit()
            flash("Note updated.", "success")
            return redirect(url_for("notes.view", nid=nid))
    return render_template("notes/fill.html", e=e, t=None, note=n, templates=[], structure=structure, vals=vals,
                           kind=FILLED_IN.get(n["template_type"], "emr"), next_url="", previous=None, copied=None,
                           types=TYPES, notes=[])


@bp.route("/<int:nid>/verify", methods=("POST",))
def verify(nid):
    if g.user is None:
        abort(403)
    n, _e = get_note(nid)
    if not can_verify(n):
        abort(403)
    db = get_db()
    db.execute("""UPDATE clinical_notes SET status = 'Verified', verified_by = ?, verified_at = datetime('now', 'localtime')
                  WHERE id = ?""", (g.user["id"], nid))
    audit("verify", "clinical_note", nid)
    db.commit()
    flash("Note verified.", "success")
    return redirect(url_for("notes.view", nid=nid))


@bp.route("/<int:nid>/delete", methods=("POST",))
def delete(nid):
    from .recycle import soft_delete
    if g.user is None:
        abort(403)
    n, e = get_note(nid)
    if not can_delete(n):
        abort(403)
    db = get_db()
    soft_delete(db, "clinical_note", nid)
    db.commit()
    flash("Note removed (entered in error). It can be restored from Master → Deleted Records.", "success")
    nxt = safe_next(request.form.get("next", ""))
    if nxt:
        return redirect(nxt)
    if FILLED_IN.get(n["template_type"]) == "nursing" and can("nursing_notes"):
        return redirect(url_for("notes.fill", eid=n["encounter_id"], kind="nursing"))
    return redirect(url_for("emr.chart", pid=n["patient_id"], eid=n["encounter_id"], tab="notes"))
