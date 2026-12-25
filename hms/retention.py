"""Data retention under the PDPL (plan phase 56b): a schedule of what is kept how long, and a job that anonymises or
removes what is past it.

**Rules** (`retention_rules`, one per kind of data the job knows how to handle; menu `privacy_retention` view / edit /
run, granted by hand). Each rule starts **off**, with a placeholder period: the hospital sets the real periods (MOH /
CBAHI record-keeping rules, its own policy) and switches the rule on.

- `patients` – patients with no activity (registration, visit, appointment, bill) for the period are **anonymised**:
  identity, contact and next-of-kin fields cleared, the name replaced, the date of birth kept as the year only,
  identification documents and photos removed, insurance policy / member numbers cleared (policies, eligibility checks,
  pre-authorisations, claims), NPHIES message bodies, HL7 message payloads and booking guest name / phone of the patient cleared. The clinical record stays, under the MRN. Never a patient with an open visit or admission, an
  unpaid bill, an open claim, an active IVF couple or frozen embryos, an active isolation, or a **retention hold**
  (`patients.retention_hold`, e.g. a legal case) – the dry run lists each with its reason.
- `nphies_messages` – request / response bodies of NPHIES messages older than the period are cleared (the log row
  with its status stays).
- `login_attempts` – sign-in attempts older than the period are deleted.
- `downtime_files` – downtime snapshots older than the period are deleted from the default folder (`DOWNTIME_DIR`,
  else `instance/downtime`; files written elsewhere with `--to` are not cleaned).

What the job never touches: the audit trail (tamper-evident chain, `security.py`) and e-invoices (ZATCA chain, the
buyer's name in the XML) – both refuse changes by design; signed consent records (OT `signer_name` / `witness`, IVF
signers, the consent text with the patient's name: evidence of consent, part of the medical record); free text
written by staff (notes, discharge summaries, incident descriptions) that may name the patient.

**Running:** the page shows a dry run (what would change); *Apply* runs the active rules (confirmed, audited
`retention_run`, each patient `anonymise`); `flask --app hms retention-run [--apply]` does the same from a scheduled
task. Every run is kept in `retention_runs`."""
import json
import os
from datetime import datetime, timedelta

import click
from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .dbapi import columns
from .modules import requires

bp = Blueprint("retention", __name__, url_prefix="/privacy/retention")

# key: (label, unit, placeholder period, what the job does)
RULES = {
    "patients": ("Inactive patients", "years", 10,
                 "Anonymise patients with no visit, appointment, bill or registration change for the period"),
    "nphies_messages": ("NPHIES message bodies", "years", 10,
                        "Clear the request / response bodies of NPHIES messages older than the period"),
    "login_attempts": ("Sign-in attempts", "days", 365, "Delete sign-in attempts older than the period"),
    "downtime_files": ("Downtime snapshots", "days", 7, "Delete downtime snapshot files older than the period"),
}
UNITS = {"years": 365, "days": 1}
ANON_NAME = "Anonymised patient"
# Patient columns the anonymisation keeps (bookkeeping and clinical flags); every other text column is cleared.
KEEP = {"id", "mrn", "full_name", "date_of_birth", "gender", "blood_group", "allergies", "allergy_status",
        "allergy_checked_by", "allergy_checked_at", "created_at", "created_by", "updated_at", "unidentified",
        "merged_into_id", "merged_at", "merged_by", "merge_reason", "estimated_age", "patient_status", "vip", "priority",
        "deleted", "deleted_at", "deleted_by", "anonymised_at", "anonymised_by", "retention_hold", "retention_hold_by",
        "retention_hold_at"}
INSURANCE_IDS = ("ins_policy_number", "ins_membership_no", "ins_employee_no", "ins_dep_mem_no")
SHOWN = 200  # candidates listed on the page


def seed(db):
    for key, (_label, unit, period, _what) in RULES.items():
        db.execute("INSERT OR IGNORE INTO retention_rules (key, period, unit) VALUES (?, ?, ?)", (key, period, unit))


def rules(db):
    rows = {r["key"]: r for r in db.execute(
        "SELECT r.*, u.full_name AS updated_by_name FROM retention_rules r LEFT JOIN users u ON u.id = r.updated_by")}
    return [{"key": k, "label": label, "what": what, "row": rows.get(k)} for k, (label, _u, _p, what) in RULES.items()]


def cutoff(rule_row, now=None):
    now = now or datetime.now()
    return (now - timedelta(days=rule_row["period"] * UNITS[rule_row["unit"]])).strftime("%Y-%m-%d %H:%M:%S")


# ---------------- inactive patients ----------------

LAST_ACTIVITY = """MAX(p.created_at, COALESCE(p.updated_at, ''),
    COALESCE((SELECT MAX(encounter_at) FROM encounters WHERE patient_id = p.id), ''),
    COALESCE((SELECT MAX(appt_date) FROM appointments WHERE patient_id = p.id), ''),
    COALESCE((SELECT MAX(bill_at) FROM bills WHERE patient_id = p.id), ''),
    COALESCE((SELECT MAX(d.created_at) FROM bb_donations d JOIN bb_donors b ON b.id = d.donor_id WHERE b.patient_id = p.id), ''),
    COALESCE((SELECT MAX(COALESCE(updated_at, created_at)) FROM bb_donors WHERE patient_id = p.id), ''),
    COALESCE((SELECT MAX(created_at) FROM bb_requests WHERE patient_id = p.id), ''))"""

BLOCKS = [
    ("Retention hold", "p.retention_hold IS NOT NULL"),
    ("Open visit", "EXISTS (SELECT 1 FROM encounters WHERE patient_id = p.id AND status = 'Open')"),
    ("In hospital", "EXISTS (SELECT 1 FROM admissions WHERE patient_id = p.id AND status IN ('Admitted', 'Discharge advised'))"),
    ("Unpaid bill", "EXISTS (SELECT 1 FROM bills WHERE patient_id = p.id AND status IN ('Unpaid', 'Partly paid') AND net - paid > 0.005)"),
    ("Open insurance claim", "EXISTS (SELECT 1 FROM insurance_claims WHERE patient_id = p.id AND status IN ('Draft', 'Submitted', 'Partly settled'))"),
    ("Active IVF couple", "EXISTS (SELECT 1 FROM ivf_couples WHERE (female_id = p.id OR male_id = p.id) AND status = 'Active')"),
    ("Frozen embryos", """EXISTS (SELECT 1 FROM ivf_embryos e JOIN ivf_couples c ON c.id = e.couple_id
                          WHERE (c.female_id = p.id OR c.male_id = p.id) AND e.status = 'Frozen')"""),
    ("In isolation", "EXISTS (SELECT 1 FROM patient_isolations WHERE patient_id = p.id AND ended_at IS NULL)"),
    ("Open blood donation", """EXISTS (SELECT 1 FROM bb_donations d JOIN bb_donors b ON b.id = d.donor_id
                               WHERE b.patient_id = p.id AND d.status IN ('Registered', 'Questionnaire sent',
                                 'Questionnaire filled', 'Questionnaire verified', 'Exam passed'))"""),
    ("Open blood request", "EXISTS (SELECT 1 FROM bb_requests WHERE patient_id = p.id AND status = 'Open')"),
    ("Open transfusion reaction", "EXISTS (SELECT 1 FROM bb_reactions WHERE patient_id = p.id AND status = 'Open')"),
    ("Active dialysis order", "EXISTS (SELECT 1 FROM dialysis_orders WHERE patient_id = p.id AND status = 'Active')"),
]


def patient_candidates(db, rule_row, limit=None):
    """[(row with last_activity, [reasons it is kept])] of patients past the period, not yet anonymised."""
    checks = ", ".join(f"({sql}) AS b{i}" for i, (_l, sql) in enumerate(BLOCKS))
    rows = db.execute(f"""SELECT * FROM (SELECT p.id, p.mrn, p.full_name, p.deleted, {LAST_ACTIVITY} AS last_activity, {checks}
                                         FROM patients p WHERE p.anonymised_at IS NULL AND p.merged_into_id IS NULL) AS x
                          WHERE last_activity < ? ORDER BY last_activity, id {'LIMIT ' + str(int(limit)) if limit else ''}""",
                      (cutoff(rule_row),)).fetchall()
    return [(r, [label for i, (label, _s) in enumerate(BLOCKS) if r[f"b{i}"]]) for r in rows]


def anonymise(db, pid, by=None):
    """Clear a patient's identity; the clinical record stays under the MRN."""
    p = db.execute("SELECT * FROM patients WHERE id = ?", (pid,)).fetchone()
    cleared = [c for c, typ in columns(db, "patients").items() if c not in KEEP and (typ or "").upper() == "TEXT"]
    dob = f"{p['date_of_birth'][:4]}-01-01" if p["date_of_birth"] and len(p["date_of_birth"]) >= 4 else None
    db.execute(f"""UPDATE patients SET {', '.join(f'{c} = NULL' for c in cleared)}, full_name = ?, date_of_birth = ?,
                   anonymised_at = datetime('now', 'localtime'), anonymised_by = ? WHERE id = ?""",
               (ANON_NAME, dob, by, pid))
    photos = [p["photo"]] + [r["photo"] for r in db.execute("SELECT photo FROM patient_photos WHERE patient_id = ?", (pid,))]
    folder = current_app.config["UPLOAD_DIR"]
    for name in filter(None, photos):
        path = os.path.join(folder, os.path.basename(name))
        if os.path.isfile(path):
            os.remove(path)
    db.execute("DELETE FROM patient_photos WHERE patient_id = ?", (pid,))
    db.execute("DELETE FROM patient_documents WHERE patient_id = ?", (pid,))
    db.execute("DELETE FROM patient_identifiers WHERE patient_id = ?", (pid,))
    db.execute(f"UPDATE patient_insurance SET {', '.join(f'{c} = NULL' for c in INSURANCE_IDS)} WHERE patient_id = ?", (pid,))
    db.execute("UPDATE patient_privacy_consents SET guardian_name = NULL WHERE patient_id = ?", (pid,))
    db.execute("UPDATE nphies_messages SET request_json = NULL, response_json = NULL WHERE patient_id = ?", (pid,))
    db.execute("UPDATE hl7_messages SET payload = '(cleared: patient anonymised)' WHERE patient_id = ?", (pid,))
    db.execute("UPDATE appointments SET guest_name = NULL, guest_phone = NULL WHERE patient_id = ?", (pid,))
    for table in ("insurance_claims", "insurance_preauths"):
        db.execute(f"UPDATE {table} SET ins_policy_number = NULL, ins_membership_no = NULL WHERE patient_id = ?", (pid,))
    db.execute("UPDATE insurance_eligibilities SET ins_policy_number = NULL WHERE patient_id = ?", (pid,))
    db.execute("""UPDATE bb_donors
                  SET id_number = 'ANON-' || id, full_name = ?, full_name_ar = NULL,
                      date_of_birth = CASE WHEN length(date_of_birth) >= 4 THEN substr(date_of_birth, 1, 4) || '-01-01' ELSE '1900-01-01' END,
                      phone = '', email = NULL, nationality = NULL, address = NULL, notes = NULL,
                      updated_at = datetime('now', 'localtime'), updated_by = ?
                  WHERE patient_id = ?""", (ANON_NAME, by, pid))
    audit("anonymise", "patient", pid, "retention")


# ---------------- the run ----------------

def downtime_folder():
    """Where downtime snapshots go: config DOWNTIME_DIR, else instance/downtime."""
    return current_app.config.get("DOWNTIME_DIR") or os.path.join(current_app.instance_path, "downtime")


def old_files(rule_row):
    folder = downtime_folder()
    if not os.path.isdir(folder):
        return []
    limit = datetime.strptime(cutoff(rule_row), "%Y-%m-%d %H:%M:%S").timestamp()
    return sorted(os.path.join(folder, f) for f in os.listdir(folder)
                  if f.startswith("downtime-") and os.path.getmtime(os.path.join(folder, f)) < limit)


def run(db, apply=False, by=None, source="Screen"):
    """Dry run (default) or apply every active rule. Returns {key: {...counts}}."""
    out = {}
    for r in rules(db):
        row = r["row"]
        if row is None or not row["active"]:
            continue
        key, res = r["key"], {}
        if key == "patients":
            found = patient_candidates(db, row)
            due = [c for c, why in found if not why]
            res = {"due": len(due), "kept": len(found) - len(due)}
            if apply:
                for c in due:
                    anonymise(db, c["id"], by)
        elif key == "nphies_messages":
            where = "created_at < ? AND (request_json IS NOT NULL OR response_json IS NOT NULL)"
            res = {"due": db.execute(f"SELECT COUNT(*) FROM nphies_messages WHERE {where}", (cutoff(row),)).fetchone()[0]}
            if apply:
                db.execute(f"UPDATE nphies_messages SET request_json = NULL, response_json = NULL WHERE {where}", (cutoff(row),))
        elif key == "login_attempts":
            res = {"due": db.execute("SELECT COUNT(*) FROM login_attempts WHERE at < ?", (cutoff(row),)).fetchone()[0]}
            if apply:
                db.execute("DELETE FROM login_attempts WHERE at < ?", (cutoff(row),))
        elif key == "downtime_files":
            files = old_files(row)
            res = {"due": len(files)}
            if apply:
                for f in files:
                    os.remove(f)
        out[key] = res
    mode = "Applied" if apply else "Dry run"
    db.execute("INSERT INTO retention_runs (run_by, mode, source, results) VALUES (?, ?, ?, ?)",
               (by, mode, source, json.dumps(out)))
    if apply:
        audit("retention_run", "retention", None, json.dumps(out))
    db.commit()
    return out


# ---------------- pages ----------------

@bp.route("/")
@requires("privacy_retention", "view")
def index():
    db = get_db()
    rs = rules(db)
    by_key = {r["key"]: r["row"] for r in rs}
    pr = by_key.get("patients")
    candidates = patient_candidates(db, pr, limit=SHOWN) if pr else []
    preview = {}
    for r in rs:
        row = r["row"]
        if r["key"] == "patients":
            found = patient_candidates(db, row)
            preview["patients"] = {"due": sum(1 for _c, why in found if not why), "kept": sum(1 for _c, why in found if why)}
        elif r["key"] == "nphies_messages":
            preview[r["key"]] = {"due": db.execute("""SELECT COUNT(*) FROM nphies_messages WHERE created_at < ?
                                     AND (request_json IS NOT NULL OR response_json IS NOT NULL)""", (cutoff(row),)).fetchone()[0]}
        elif r["key"] == "login_attempts":
            preview[r["key"]] = {"due": db.execute("SELECT COUNT(*) FROM login_attempts WHERE at < ?", (cutoff(row),)).fetchone()[0]}
        else:
            preview[r["key"]] = {"due": len(old_files(row))}
    holds = db.execute("""SELECT p.id, p.mrn, p.full_name, p.retention_hold, p.retention_hold_at, u.full_name AS hold_by
                          FROM patients p LEFT JOIN users u ON u.id = p.retention_hold_by
                          WHERE p.retention_hold IS NOT NULL ORDER BY p.retention_hold_at DESC""").fetchall()
    runs = db.execute("""SELECT r.*, u.full_name AS run_by_name FROM retention_runs r LEFT JOIN users u ON u.id = r.run_by
                         ORDER BY r.id DESC LIMIT 15""").fetchall()
    return render_template("privacy/retention.html", rules=rs, preview=preview, candidates=candidates, holds=holds,
                           runs=runs, SHOWN=SHOWN, UNITS=UNITS)


@bp.route("/rules", methods=("POST",))
@requires("privacy_retention", "edit")
def save_rules():
    db = get_db()
    f = request.form
    changed = []
    for r in rules(db):
        row, key = r["row"], r["key"]
        try:
            period = int(f.get(f"period_{key}", ""))
        except ValueError:
            flash(f"Enter a whole number for “{r['label']}”.", "error")
            return redirect(url_for("retention.index"))
        unit = f.get(f"unit_{key}")
        if period < 1 or unit not in UNITS or (unit == "days" and key == "patients"):
            flash(f"Enter a period of at least 1 for “{r['label']}” (patients in years).", "error")
            return redirect(url_for("retention.index"))
        active = 1 if f.get(f"active_{key}") else 0
        basis = f.get(f"basis_{key}", "").strip()[:200] or None
        if active and not basis:
            flash(f"Enter the basis (the regulation or policy) before switching on “{r['label']}”.", "error")
            return redirect(url_for("retention.index"))
        if (period, unit, active, basis) != (row["period"], row["unit"], row["active"], row["basis"]):
            db.execute("""UPDATE retention_rules SET period = ?, unit = ?, active = ?, basis = ?,
                          updated_at = datetime('now', 'localtime'), updated_by = ? WHERE key = ?""",
                       (period, unit, active, basis, g.user["id"], key))
            changed.append(f"{key}: {period} {unit}{' on' if active else ' off'}")
    if changed:
        audit("retention_rules", "retention", None, "; ".join(changed))
    db.commit()
    flash("Retention schedule saved." if changed else "Nothing changed.", "success" if changed else "warning")
    return redirect(url_for("retention.index"))


@bp.route("/run", methods=("POST",))
@requires("privacy_retention", "run")
def apply_run():
    db = get_db()
    if not any(r["row"] and r["row"]["active"] for r in rules(db)):
        flash("No rule is switched on: set the periods and switch the rules on first.", "error")
        return redirect(url_for("retention.index"))
    out = run(db, apply=True, by=g.user["id"])
    done = ", ".join(f"{RULES[k][0]}: {v['due']}" for k, v in out.items())
    flash(f"Retention applied – {done}.", "success")
    return redirect(url_for("retention.index"))


@bp.route("/hold", methods=("POST",))
@requires("privacy_retention", "edit")
def hold():
    db = get_db()
    mrn, reason = request.form.get("mrn", "").strip(), request.form.get("reason", "").strip()[:200]
    p = db.execute("SELECT id, full_name, anonymised_at FROM patients WHERE mrn = ? COLLATE NOCASE", (mrn,)).fetchone() if mrn else None
    if p is None:
        flash(f"No patient with MRN {mrn or '(empty)'}.", "error")
    elif p["anonymised_at"]:
        flash(f"{mrn} is already anonymised.", "error")
    elif not reason:
        flash("Enter why the record must be kept (e.g. a legal case and its reference).", "error")
    else:
        db.execute("""UPDATE patients SET retention_hold = ?, retention_hold_by = ?, retention_hold_at = datetime('now', 'localtime')
                      WHERE id = ?""", (reason, g.user["id"], p["id"]))
        audit("retention_hold", "patient", p["id"], reason)
        db.commit()
        flash(f"Retention hold placed on {mrn}.", "success")
    return redirect(url_for("retention.index"))


@bp.route("/hold/<int:pid>/release", methods=("POST",))
@requires("privacy_retention", "edit")
def release(pid):
    db = get_db()
    p = db.execute("SELECT mrn, retention_hold FROM patients WHERE id = ?", (pid,)).fetchone()
    if p is None or p["retention_hold"] is None:
        abort(404)
    db.execute("UPDATE patients SET retention_hold = NULL, retention_hold_by = NULL, retention_hold_at = NULL WHERE id = ?", (pid,))
    audit("retention_release", "patient", pid, p["retention_hold"])
    db.commit()
    flash(f"Retention hold released on {p['mrn']}.", "success")
    return redirect(url_for("retention.index"))


def register_cli(app):
    @app.cli.command("retention-run")
    @click.option("--apply", "do_apply", is_flag=True, help="Apply the active rules (default: dry run).")
    def retention_run_command(do_apply):
        """Run the data retention schedule (dry run unless --apply)."""
        out = run(get_db(), apply=do_apply, source="CLI")
        if not out:
            click.echo("No retention rule is switched on.")
        for k, v in out.items():
            extra = f" ({v['kept']} kept: hold, open visit, unpaid bill …)" if "kept" in v else ""
            click.echo(f"{RULES[k][0]}: {v['due']} {'done' if do_apply else 'due'}{extra}")
