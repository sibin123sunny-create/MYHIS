"""Patient allergies and the allergy check on prescribing and dispensing.

Allergies are recorded per patient (EMR chart → Allergies) generic-wise (a generic from the Generic
Master), drug-class-wise (a class of the Generic Master, e.g. Penicillin), or to a food or anything
else. One allergen can have several reactions, each with its own severity (allergy_reactions); the
allergy's severity is the worst of them. Active allergies show as a red banner on the EMR chart and
the pharmacy screens.

A medicine matches when its generic is the allergy's generic (or a combination containing it), or its
generic's class contains the allergy's drug class (so "Penicillin" covers every penicillin class); a
medicine typed as free text matches a drug allergy whose name it contains. Prescribing or dispensing a
matching medicine needs a reason; each one is kept in allergy_overrides.
"""
from flask import Blueprint, abort, flash, g, redirect, request, url_for

from .errors import json_endpoint
from .db import audit, get_db
from .holds import saves_for
from .modules import ORDER_LOOKUP_MENUS, requires

bp = Blueprint("allergies", __name__, url_prefix="/emr/allergies")

TYPES = ["Drug", "Drug class", "Food", "Other"]
SEVERITIES = ["Mild", "Moderate", "Severe", "Life-threatening"]
CLOSE_STATUS = ["Resolved", "Entered in error"]
REACTIONS = ["Rash", "Urticaria (hives)", "Itching", "Angioedema (swelling)", "Anaphylaxis", "Bronchospasm / wheeze",
             "Shortness of breath", "Nausea / vomiting", "Diarrhoea", "Abdominal pain", "Fever", "Hypotension",
             "Stevens-Johnson syndrome", "Photosensitivity", "Headache", "Dizziness"]
RANK = {s_: i for i, s_ in enumerate(SEVERITIES)}


def patient_allergies(db, pid, active=True):
    """The patient's allergies (dicts) with their active reactions, worst first."""
    rows = [dict(r) for r in db.execute(
        "SELECT a.*, u.full_name AS by_name FROM patient_allergies a LEFT JOIN users u ON u.id = a.created_by "
        "WHERE a.patient_id = ?" + (" AND a.status = 'Active'" if active else ""), (pid,))]
    reactions = {}
    if rows:
        ids = [a["id"] for a in rows]
        for r in db.execute(f"""SELECT r.*, u.full_name AS by_name FROM allergy_reactions r LEFT JOIN users u ON u.id = r.created_by
                                WHERE r.allergy_id IN ({','.join('?' * len(ids))}) AND r.status = 'Active'""", ids):
            reactions.setdefault(r["allergy_id"], []).append(dict(r))
    for a in rows:
        a["reactions"] = sorted(reactions.get(a["id"], []), key=lambda r: (-RANK[r["severity"]], r["reaction"].lower()))
        if a["reactions"]:
            a["severity"] = a["reactions"][0]["severity"]
    rows.sort(key=lambda a: (a["status"] != "Active", -RANK.get(a["severity"], 0), a["allergen"].lower()))
    return rows


def describe(a):
    kind = {"Drug class": " (drug class)", "Food": " (food)"}.get(a["allergen_type"], "")
    reactions = a.get("reactions") if isinstance(a, dict) else None
    if reactions:
        return f"{a['allergen']}{kind}: " + ", ".join(f"{r['reaction']} ({r['severity']})" for r in reactions)
    return f"{a['allergen']}{kind} – {a['severity']}"


def refresh_severity(db, aid):
    """Keep the allergy's severity (and summary reaction) in step with its active reactions."""
    rs = db.execute("SELECT reaction, severity FROM allergy_reactions WHERE allergy_id = ? AND status = 'Active'",
                    (aid,)).fetchall()
    if rs:
        worst = max(rs, key=lambda r: RANK[r["severity"]])
        db.execute("UPDATE patient_allergies SET severity = ?, reaction = ? WHERE id = ?",
                   (worst["severity"], ", ".join(r["reaction"] for r in rs)[:200], aid))


def reaction_rows(f):
    """(reaction, severity) pairs from the form, and errors."""
    out, errors, seen = [], [], set()
    for n, (rx, sev) in enumerate(zip(f.getlist("reaction"), f.getlist("severity")), 1):
        rx = " ".join(rx.split())[:120]
        if not rx and not sev:
            continue
        if not rx:
            errors.append(f"Reaction {n}: enter the reaction.")
        elif sev not in SEVERITIES:
            errors.append(f"Reaction {n} ({rx}): choose the severity.")
        elif rx.lower() in seen:
            errors.append(f"{rx} is listed twice.")
        else:
            seen.add(rx.lower())
            out.append((rx, sev))
    if not out and not errors:
        errors.append("Add at least one reaction with its severity.")
    return out, errors


def add_reactions(db, aid, pairs):
    have = {r[0].lower() for r in db.execute("SELECT reaction FROM allergy_reactions WHERE allergy_id = ? AND status = 'Active'",
                                            (aid,))}
    added = [(rx, sev) for rx, sev in pairs if rx.lower() not in have]
    db.executemany("INSERT INTO allergy_reactions (allergy_id, reaction, severity, created_by) VALUES (?, ?, ?, ?)",
                   [(aid, rx, sev, g.user["id"]) for rx, sev in added])
    refresh_severity(db, aid)
    return added


def class_options(db):
    return [r[0] for r in db.execute("SELECT drug_class FROM drug_generics WHERE drug_class IS NOT NULL "
                                     "AND trim(drug_class) != '' GROUP BY drug_class ORDER BY lower(drug_class), drug_class")]


def generic_of_item(db, item_id):
    r = db.execute("SELECT d.generic_id FROM drug_items i JOIN drug_doses d ON d.id = i.dose_id WHERE i.id = ?",
                   (item_id,)).fetchone()
    return r[0] if r else None


def matches(db, pid, generic_id=None, text=None, allergies=None):
    """The patient's active drug allergies that the medicine (a generic, or free text) falls under."""
    allergies = patient_allergies(db, pid) if allergies is None else allergies
    drug = [a for a in allergies if a["allergen_type"] in ("Drug", "Drug class")]
    if not drug:
        return []
    if generic_id:
        gen = db.execute("SELECT name, drug_class FROM drug_generics WHERE id = ?", (generic_id,)).fetchone()
        if gen is None:
            return []
        cls = (gen["drug_class"] or "").lower()
        parts = {x.strip().lower() for x in gen["name"].split("+")}   # a combination: each of its generics
        return [a for a in drug
                if (a["allergen_type"] == "Drug" and (a["generic_id"] == generic_id or a["allergen"].lower() in parts))
                or (a["allergen_type"] == "Drug class" and cls and (a["drug_class"] or "").strip().lower() in cls)]
    t = (text or "").lower()
    return [a for a in drug if t and a["allergen"].lower() in t]


def record_overrides(db, pid, found, context, drug, reason, medication_id=None, bill_id=None):
    for a in found:
        db.execute("""INSERT INTO allergy_overrides (patient_id, allergy_id, context, medication_id, bill_id, drug, allergy,
                                                     reason, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                   (pid, a["id"], context, medication_id, bill_id, drug, describe(a), reason[:300], g.user["id"]))


def overrides(db, pid):
    return db.execute("""SELECT o.*, u.full_name AS by_name FROM allergy_overrides o LEFT JOIN users u ON u.id = o.created_by
                         WHERE o.patient_id = ? ORDER BY o.id DESC""", (pid,)).fetchall()


def allergy_check(db, pid):
    """{"status": "NKA" or None, "at", "by"}: whether "no known allergies" was recorded, for the banner."""
    r = db.execute("""SELECT p.allergy_status, p.allergy_checked_at, u.full_name AS by_name FROM patients p
                      LEFT JOIN users u ON u.id = p.allergy_checked_by WHERE p.id = ?""", (pid,)).fetchone()
    return {"status": r["allergy_status"] if r else None, "at": r["allergy_checked_at"] if r else None,
            "by": r["by_name"] if r else None}


def back(pid):
    return redirect(url_for("emr.chart", pid=pid, eid=request.form.get("eid", type=int) or None, tab="allergies"))


def get_allergy(aid):
    from .emr import chart_patient
    a = get_db().execute("SELECT * FROM patient_allergies WHERE id = ?", (aid,)).fetchone()
    if a is None:
        abort(404)
    chart_patient(a["patient_id"])
    return a


def save_allergy(db, pid, f):
    """(saved, messages) from an allergy form. Shared by the EMR chart and the nursing intake."""
    kind = f.get("allergen_type")
    name = " ".join(f.get("allergen", "").split())[:120]
    notes = f.get("notes", "").strip()[:300] or None
    pairs, errors = reaction_rows(f)
    generic_id = drug_class = None
    if kind not in TYPES:
        errors.insert(0, "Choose what the patient is allergic to: generic, drug class, food or other.")
    elif not name:
        errors.insert(0, "Enter the allergen.")
    elif kind == "Drug":
        gen = db.execute("SELECT id, name FROM drug_generics WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
        if gen is None:
            errors.insert(0, f"{name} is not in the Generic Master: choose the generic from the list, or record it as Other.")
        else:
            generic_id, name = gen["id"], gen["name"]
    elif kind == "Drug class":
        cls = next((c for c in class_options(db) if c.lower() == name.lower()), None)
        drug_class = name = cls or name
    if errors:
        return False, errors
    old = db.execute("SELECT id, allergen FROM patient_allergies WHERE patient_id = ? AND status = 'Active' AND allergen_type = ? "
                     "AND allergen = ? COLLATE NOCASE", (pid, kind, name)).fetchone()
    if old:
        name = old["allergen"]
        added = add_reactions(db, old["id"], pairs)
        if not added:
            return False, [f"These reactions to {name} are already recorded."]
        audit("edit", "allergy", old["id"])
        return True, [f"{len(added)} reaction{'s' if len(added) != 1 else ''} added to the allergy to {name}."]
    db.execute("UPDATE patients SET allergy_status = NULL WHERE id = ? AND allergy_status = 'NKA'", (pid,))  # no longer NKA
    aid = db.execute("""INSERT INTO patient_allergies (patient_id, allergen_type, allergen, generic_id, drug_class, severity,
                                                        notes, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                      (pid, kind, name, generic_id, drug_class, pairs[0][1], notes, g.user["id"])).lastrowid
    add_reactions(db, aid, pairs)
    audit("create", "allergy", aid)
    return True, [f"Allergy to {name} recorded."]


def save_nka(db, pid, clear=False):
    """(saved, message) for no known allergies. Shared by the EMR chart and the nursing intake."""
    if clear:
        db.execute("UPDATE patients SET allergy_status = NULL WHERE id = ?", (pid,))
        audit("nka_clear", "patient", pid)
        return True, "“No known allergies” removed: the allergy status is not recorded."
    if db.execute("SELECT 1 FROM patient_allergies WHERE patient_id = ? AND status = 'Active'", (pid,)).fetchone():
        return False, ("The patient has active allergies: remove them (resolved / entered in error) before recording "
                       "“No known allergies”.")
    db.execute("""UPDATE patients SET allergy_status = 'NKA', allergy_checked_by = ?,
                  allergy_checked_at = datetime('now', 'localtime') WHERE id = ?""", (g.user["id"], pid))
    audit("nka", "patient", pid)
    return True, "Recorded: no known allergies."


@bp.route("/patient/<int:pid>", methods=("POST",))
@saves_for("patient")
@requires("emr_patients", "consult")
def add(pid):
    """Record an allergy with its reactions; for an allergen already on the list, add the new reactions to it."""
    from .emr import chart_patient
    chart_patient(pid)
    db = get_db()
    saved, messages = save_allergy(db, pid, request.form)
    if saved:
        db.commit()
    for m in messages:
        flash(m, "success" if saved else "error")
    return back(pid)


@bp.route("/patient/<int:pid>/nka", methods=("POST",))
@saves_for("patient")
@requires("emr_patients", "consult")
def set_nka(pid):
    """Record "no known allergies" (asked, none found), or clear it."""
    from .emr import chart_patient
    chart_patient(pid)
    db = get_db()
    saved, message = save_nka(db, pid, bool(request.form.get("clear")))
    if saved:
        db.commit()
    flash(message, "success" if saved else "error")
    return back(pid)


@bp.route("/<int:aid>/reactions", methods=("POST",))
@saves_for("allergy")
@requires("emr_patients", "consult")
def add_reaction(aid):
    a = get_allergy(aid)
    db = get_db()
    pairs, errors = reaction_rows(request.form)
    if a["status"] != "Active":
        errors = ["This allergy is no longer active."]
    if errors:
        for m in errors:
            flash(m, "error")
        return back(a["patient_id"])
    added = add_reactions(db, aid, pairs)
    if not added:
        flash(f"That reaction to {a['allergen']} is already recorded.", "error")
        return back(a["patient_id"])
    audit("edit", "allergy", aid)
    db.commit()
    flash(f"Reaction added to the allergy to {a['allergen']}.", "success")
    return back(a["patient_id"])


@bp.route("/reaction/<int:rid>/remove", methods=("POST",))
@saves_for("reaction")
@requires("emr_patients", "consult")
def remove_reaction(rid):
    db = get_db()
    r = db.execute("SELECT * FROM allergy_reactions WHERE id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)
    a = get_allergy(r["allergy_id"])
    reason = request.form.get("reason", "").strip()[:200]
    left = db.execute("SELECT COUNT(*) FROM allergy_reactions WHERE allergy_id = ? AND status = 'Active'",
                      (a["id"],)).fetchone()[0]
    if r["status"] != "Active":
        flash("This reaction is already removed.", "error")
    elif left <= 1:
        flash("An allergy needs at least one reaction: remove the allergy instead.", "error")
    elif not reason:
        flash("Give the reason.", "error")
    else:
        db.execute("""UPDATE allergy_reactions SET status = 'Entered in error', status_reason = ?, status_by = ?,
                      status_at = datetime('now', 'localtime') WHERE id = ?""", (reason, g.user["id"], rid))
        refresh_severity(db, a["id"])
        audit("edit", "allergy", a["id"])
        db.commit()
        flash(f"Reaction {r['reaction']} removed from the allergy to {a['allergen']}.", "success")
    return back(a["patient_id"])


@bp.route("/<int:aid>/close", methods=("POST",))
@saves_for("allergy")
@requires("emr_patients", "consult")
def close(aid):
    a = get_allergy(aid)
    db = get_db()
    status = request.form.get("status")
    reason = request.form.get("reason", "").strip()[:200]
    if a["status"] != "Active":
        flash("This allergy is no longer active.", "error")
    elif status not in CLOSE_STATUS:
        flash("Choose resolved or entered in error.", "error")
    elif not reason:
        flash("Give the reason.", "error")
    else:
        db.execute("""UPDATE patient_allergies SET status = ?, status_reason = ?, status_by = ?,
                      status_at = datetime('now', 'localtime') WHERE id = ?""", (status, reason, g.user["id"], aid))
        audit("close", "allergy", aid)
        db.commit()
        flash(f"Allergy to {a['allergen']} marked {status.lower()}.", "success")
    return back(a["patient_id"])


@bp.route("/patient/<int:pid>/check")
@requires(ORDER_LOOKUP_MENUS, "view")
@json_endpoint
def check(pid):
    """Allergies a medicine being prescribed matches (for the warning before saving)."""
    from .emr import chart_patient
    chart_patient(pid)
    db = get_db()
    gid = request.args.get("generic_id", type=int)
    drug = None if gid else request.args.get("drug", "")
    found = matches(db, pid, gid, drug)
    from . import interactions
    return {"matches": [describe(a) for a in found], "alerts": interactions.check(db, pid, gid, drug)}
