"""Merging patient records: a duplicate (typically an unknown ER patient later found to be registered) is folded into
the record that is kept.

Every row that belongs to the duplicate (visits, orders, bills, results, allergies, documents, IVF links …; the
columns in MOVE) is moved to the kept record; text copied onto records (names on consents, order descriptions) is not
rewritten. Empty fields of the kept record are filled from the duplicate (never the placeholder name). The duplicate is
soft-deleted with `merged_into_id`: opening it goes to the kept record, its MRN still finds the kept record, and it
can't be restored. `patient_merges` keeps the ids of every row moved (a merge can't be undone on screen).
Menu `patient_merge` (view / merge), granted by hand.
"""
import json

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .errors import RuleError
from .modules import require, requires

bp = Blueprint("merge", __name__, url_prefix="/patients/merge")

# Every column that points at a patient, with its label. A test fails when a table gets a new patient column
# that isn't listed here: decide how it merges, then add it.
MOVE = [
    ("encounters", "patient_id", "Visits"), ("appointments", "patient_id", "Appointments"),
    ("bills", "patient_id", "Bills"), ("service_orders", "patient_id", "Service orders"),
    ("lab_samples", "patient_id", "Lab samples"), ("critical_alerts", "patient_id", "Critical results"),
    ("clinical_reports", "patient_id", "Clinical reports"), ("clinical_notes", "patient_id", "Notes"),
    ("encounter_diagnoses", "patient_id", "Diagnoses"), ("medications", "patient_id", "Medications"),
    ("vitals", "patient_id", "Vitals"), ("assessments", "patient_id", "Assessments"),
    ("nursing_intake", "patient_id", "Nursing intake"),
    ("patient_allergies", "patient_id", "Allergies"), ("allergy_overrides", "patient_id", "Allergy overrides"),
    ("prescribing_overrides", "patient_id", "Prescribing overrides"),
    ("admission_requests", "patient_id", "Admission requests"), ("admissions", "patient_id", "Admissions"),
    ("verbal_orders", "patient_id", "Verbal orders"), ("patient_indents", "patient_id", "Patient indents"),
    ("dental_entries", "patient_id", "Dental chart"), ("perio_exams", "patient_id", "Periodontal exams"),
    ("dental_images", "patient_id", "Dental images"), ("dental_lab_orders", "patient_id", "Dental lab orders"),
    ("ivf_couples", "female_id", "IVF couple (female)"), ("ivf_couples", "male_id", "IVF couple (male)"),
    ("ivf_cycles", "female_id", "IVF cycles (female)"), ("ivf_cycles", "male_id", "IVF cycles (male)"),
    ("patient_documents", "patient_id", "Identification documents"), ("patient_insurance", "patient_id", "Insurance"),
    ("patient_photos", "patient_id", "Old photos"),
    ("ot_requests", "patient_id", "Surgery requests"),
    ("insurance_preauths", "patient_id", "Pre-authorisations"),
    ("insurance_claims", "patient_id", "Insurance claims"),
    ("nphies_messages", "patient_id", "NPHIES messages"),
    ("hl7_messages", "patient_id", "HL7 messages"),
    ("helpdesk_tickets", "patient_id", "Helpdesk tickets"),
    ("appointment_waitlist", "patient_id", "Waitlist entries"),
    ("patient_identifiers", "patient_id", "Numbers in other systems"),
    ("patient_family_links", "patient_id", "Family links"),
    ("patient_family_links", "related_patient_id", "Family links (as relative)"),
    ("patient_access_breaks", "patient_id", "Break-the-glass openings"),
    ("appointment_referrals", "patient_id", "Appointment referrals"),
    ("no_show_overrides", "patient_id", "No-show block lifts"),
    ("portal_accounts", "patient_id", "Patient portal accounts"),
    ("portal_activation_codes", "patient_id", "Portal activation codes"),
    ("patient_surveys", "patient_id", "Patient satisfaction surveys"),
    ("rad_doses", "patient_id", "Radiation dose records"),
    ("pro_requests", "patient_id", "Patient-reported outcome questionnaires"),
    ("insurance_eligibilities", "patient_id", "Eligibility checks"),
    ("mar_scan_logs", "patient_id", "MAR barcode scans"),
    ("ews_alerts", "patient_id", "early warning alerts"),
    ("incidents", "patient_id", "incident reports"),
    ("patient_isolations", "patient_id", "isolation precautions"),
    ("hai_cases", "patient_id", "hospital-acquired infections"),
    ("patient_privacy_consents", "patient_id", "privacy consents"),
    ("bb_donors", "patient_id", "blood bank donors"),
    ("bb_requests", "patient_id", "blood requests"),
    ("bb_patient_samples", "patient_id", "blood bank samples"),
    ("bb_issues", "patient_id", "blood issued"),
    ("bb_reactions", "patient_id", "transfusion reactions"),
    ("cssd_packs", "patient_id", "sterile packs used"),
    ("ot_implant_uses", "patient_id", "implants"),
    ("cssd_nonconformances", "patient_id", "sterilization non-conformances"),
    ("cssd_recall_notices", "patient_id", "sterilization recall notices"),
    ("ob_pregnancies", "patient_id", "pregnancy episodes"),
    ("ob_babies", "baby_patient_id", "newborn records"),
    ("nicu_episodes", "patient_id", "NICU episodes"),
    ("icu_episodes", "patient_id", "ICU episodes"),
    ("pharm_interventions", "patient_id", "pharmacist interventions"),
    ("pom_items", "patient_id", "patient's own medicines"),
    ("cd_wastage", "patient_id", "controlled drug wastage"),
    ("cmp_orders", "patient_id", "compounding orders"),
    ("pca_orders", "patient_id", "PCA orders"),
    ("adr_reports", "patient_id", "ADR reports"),
    ("path_cases", "patient_id", "pathology cases"),
    ("path_cancer_cases", "patient_id", "cancer registry log"),
    ("onc_episodes", "patient_id", "oncology episodes"),
    ("patient_advances", "patient_id", "patient advances"),
    ("advance_allocations", "patient_id", "advance applications"),
    ("micro_cases", "patient_id", "microbiology cases"),
    ("mort_deaths", "patient_id", "death records"),
    ("mr_coding", "patient_id", "coding abstracts"),
    ("mr_queries", "patient_id", "coder queries"),
    ("mr_roi_requests", "patient_id", "release-of-information requests"),
    ("rehab_referrals", "patient_id", "rehabilitation referrals"),
    ("nb_referrals", "patient_id", "newborn referrals"),
    ("diet_orders", "patient_id", "diet orders"),
    ("nutrition_screens", "patient_id", "nutritional screens"),
    ("diet_trays", "patient_id", "meal trays"),
    ("nutrition_consults", "patient_id", "nutrition counselling"),
    ("meal_requests", "patient_id", "extra and companion meals"),
    ("er_ems_handovers", "patient_id", "ER ambulance handovers"),
    ("diet_order_requests", "patient_id", "diet order requests"),
    ("dialysis_patients", "patient_id", "dialysis enrolments"),
    ("dialysis_access", "patient_id", "vascular access records"),
    ("dialysis_sessions", "patient_id", "dialysis sessions"),
    ("dialysis_orders", "patient_id", "dialysis orders"),
    ("dialysis_approvals", "patient_id", "dialysis insurance approvals"),
    ("amb_requests", "patient_id", "ambulance transport requests"),
    ("hc_enrolments", "patient_id", "home care enrolments"),
    ("tm_sessions", "patient_id", "telemedicine sessions"),
    ("nafath_requests", "patient_id", "Nafath verification requests"),
    ("tm_monitor_readings", "patient_id", "telemedicine monitoring readings"),
    ("tm_rpm_enrolments", "patient_id", "remote monitoring enrolments"),
    ("tm_rpm_alerts", "patient_id", "remote monitoring alerts"),
]
# Patient columns that stay as they are: the merge's own bookkeeping.
NOT_MOVED = {("patients", "merged_into_id"), ("patient_merges", "keep_id"), ("patient_merges", "dup_id")}
# Patient fields never copied from the duplicate (identity, bookkeeping) – the rest fill the kept record's blanks.
NOT_COPIED = {"id", "mrn", "full_name", "full_name_ar", "first_name", "middle_name", "last_name", "family_name",
              "first_name_ar", "middle_name_ar", "last_name_ar", "family_name_ar", "created_at", "created_by",
              "deleted", "deleted_at", "deleted_by", "unidentified", "estimated_age", "date_of_birth",
              "merged_into_id", "merged_at", "merged_by", "merge_reason", "vip", "priority", "patient_status",
              "allergy_status", "anonymised_at", "anonymised_by"}
# retention_hold / _by / _at are copied when the kept record has none: a legal hold on either record keeps both.


def _patient(db, pid):
    return db.execute("SELECT * FROM patients WHERE id = ?", (pid,)).fetchone() if pid else None


def by_mrn(db, mrn):
    return db.execute("SELECT * FROM patients WHERE mrn = ? COLLATE NOCASE", ((mrn or "").strip(),)).fetchone()


def counts(db, pid):
    return [(label, db.execute(f"SELECT COUNT(*) FROM {t} WHERE {c} = ?", (pid,)).fetchone()[0])
            for t, c, label in MOVE]


def problems(db, keep, dup):
    """Why these two can't be merged (empty list when they can)."""
    from .ipd import CURRENT
    if keep is None or dup is None:
        return ["Choose both records (by MRN)."]
    if keep["id"] == dup["id"]:
        return ["Choose two different records."]
    out = []
    for p in (keep, dup):
        if p["anonymised_at"]:
            out.append(f"{p['mrn']} was anonymised by the retention job: its identity can't be checked any more.")
        if p["deleted"]:
            out.append(f"{p['mrn']} is " + ("already merged into another record." if p["merged_into_id"] else "deleted."))
    if keep["unidentified"] and not dup["unidentified"]:
        out.append(f"{keep['mrn']} is the unknown (ER) record and {dup['mrn']} the registered one: keep the registered "
                   "record and merge the unknown one into it.")
    if keep["gender"] in ("Male", "Female") and dup["gender"] in ("Male", "Female") and keep["gender"] != dup["gender"]:
        out.append(f"The genders differ ({keep['gender']} / {dup['gender']}): correct the wrong record first.")
    both = lambda sql: all(db.execute(sql, (p["id"],)).fetchone() for p in (keep, dup))
    if both(f"SELECT 1 FROM admissions WHERE patient_id = ? AND status IN {CURRENT}"):
        out.append("Both records have a current admission: discharge or cancel one of them first.")
    if both("SELECT 1 FROM admission_requests WHERE patient_id = ? AND status = 'Requested'"):
        out.append("Both records have an admission request waiting: cancel one of them first.")
    if both("SELECT 1 FROM ivf_couples WHERE ? IN (female_id, male_id) AND status = 'Active'"):
        out.append("Both records are in an active IVF couple: unlink one couple first.")
    return out


def merge(db, keep, dup, reason):
    """Move the duplicate's rows to the kept record, fill its blanks, close the duplicate. Returns (moved, warnings)."""
    errs = problems(db, keep, dup)
    if errs:
        raise RuleError(" ".join(errs))
    moved = {}
    # the same isolation active on both records: keep the kept record's (one active per patient and kind)
    db.execute("""UPDATE patient_isolations SET ended_at = datetime('now', 'localtime'), end_reason = ?
                  WHERE patient_id = ? AND ended_at IS NULL AND kind IN
                      (SELECT kind FROM patient_isolations WHERE patient_id = ? AND ended_at IS NULL)""",
               (f"Merged into {keep['mrn']}", dup["id"], keep["id"]))
    for t, c, _label in MOVE:
        ids = [r[0] for r in db.execute(f"SELECT id FROM {t} WHERE {c} = ?", (dup["id"],))]
        if ids:
            db.execute(f"UPDATE {t} SET {c} = ? WHERE {c} = ?", (keep["id"], dup["id"]))
            moved[f"{t}.{c}"] = ids
    # the kept record: blanks filled from the duplicate, flags combined
    cols = {}
    for k in dup.keys():
        if k in NOT_COPIED:
            continue
        if keep[k] in (None, "") and dup[k] not in (None, ""):
            cols[k] = dup[k]
    if not keep["date_of_birth"] and dup["date_of_birth"]:
        cols.update(date_of_birth=dup["date_of_birth"], estimated_age=dup["estimated_age"])
    if keep["allergies"] and dup["allergies"] and keep["allergies"] != dup["allergies"]:
        cols["allergies"] = f"{keep['allergies']}; {dup['allergies']}"[:500]
    if dup["vip"] and not keep["vip"]:
        cols["vip"] = dup["vip"]
    if dup["priority"] and not keep["priority"]:
        cols["priority"] = dup["priority"]
    if dup["patient_status"] == "Deceased":
        cols["patient_status"] = "Deceased"
    has_allergy = db.execute("SELECT 1 FROM patient_allergies WHERE patient_id = ? AND status = 'Active'",
                             (keep["id"],)).fetchone()
    if has_allergy:
        cols["allergy_status"] = None
    elif not keep["allergy_status"] and dup["allergy_status"]:
        cols["allergy_status"] = dup["allergy_status"]
    cols["unidentified"] = 0 if not keep["unidentified"] else int(bool(dup["unidentified"]))
    db.execute(f"UPDATE patients SET {', '.join(k + ' = ?' for k in cols)} WHERE id = ?", [*cols.values(), keep["id"]])
    from .frontdesk import after_merge
    after_merge(db, keep["id"])
    db.execute("""UPDATE patients SET deleted = 1, deleted_at = datetime('now', 'localtime'), deleted_by = ?,
                  merged_into_id = ?, merged_at = datetime('now', 'localtime'), merged_by = ?, merge_reason = ?
                  WHERE id = ?""", (g.user["id"], keep["id"], g.user["id"], reason, dup["id"]))
    db.execute("""INSERT INTO patient_merges (keep_id, dup_id, dup_mrn, keep_mrn, reason, moved, merged_by)
                  VALUES (?, ?, ?, ?, ?, ?, ?)""",
               (keep["id"], dup["id"], dup["mrn"], keep["mrn"], reason, json.dumps(moved), g.user["id"]))
    audit("merge_keep", "patient", keep["id"])
    audit("merge_into", "patient", dup["id"])
    return moved, safety_warnings(db, keep["id"], moved)


def safety_warnings(db, pid, moved):
    """The moved medicines were checked against the duplicate's (often empty) allergy list: check them again against
    the kept patient's allergies. Warns only."""
    from .allergies import matches
    out = []
    for mid in moved.get("medications.patient_id", []):
        m = db.execute("SELECT * FROM medications WHERE id = ? AND status = 'Active' AND deleted = 0", (mid,)).fetchone()
        if m is None:
            continue
        hit = matches(db, pid, generic_id=m["generic_id"], text=None if m["generic_id"] else m["drug"])
        if hit:
            out.append(f"{m['drug']} – allergy to {', '.join(a['allergen'] for a in hit)}")
    a = db.execute("""SELECT a.id, e.encounter_no FROM admissions a JOIN encounters e ON e.id = a.encounter_id
                      WHERE a.patient_id = ? AND a.status IN ('Admitted', 'Discharge advised')""", (pid,)).fetchone()
    if a and a["id"] in moved.get("admissions.patient_id", []):
        out.append(f"The patient is admitted ({a['encounter_no']}): reprint the wristband, it shows the old MRN.")
    return out


def candidates(db, limit=50):
    """Possible duplicate patients already on file: the same ID document number, or the same
    name + birth date + phone."""
    groups = []
    for r in db.execute("""SELECT d.doc_value, MIN(d.doc_type) AS doc_type, COUNT(DISTINCT d.patient_id) AS n
                           FROM patient_documents d JOIN patients p ON p.id = d.patient_id
                           WHERE d.deleted = 0 AND p.deleted = 0 AND p.merged_into_id IS NULL
                           GROUP BY d.doc_value HAVING COUNT(DISTINCT d.patient_id) > 1 ORDER BY n DESC LIMIT ?""", (limit,)).fetchall():
        rows = db.execute("""SELECT DISTINCT p.id, p.mrn, p.full_name, p.date_of_birth, p.phone
                             FROM patient_documents d JOIN patients p ON p.id = d.patient_id
                             WHERE d.deleted = 0 AND d.doc_value = ? AND p.deleted = 0 AND p.merged_into_id IS NULL
                             ORDER BY p.id""", (r["doc_value"],)).fetchall()
        groups.append({"kind": f"Same ID ({r['doc_type'] or 'document'})", "key": r["doc_value"], "rows": rows})
    for r in db.execute("""SELECT lower(full_name) AS k, date_of_birth, phone, COUNT(*) AS n FROM patients
                           WHERE deleted = 0 AND merged_into_id IS NULL AND phone IS NOT NULL AND phone != ''
                           GROUP BY lower(full_name), date_of_birth, phone HAVING COUNT(*) > 1
                           ORDER BY n DESC LIMIT ?""", (limit,)).fetchall():
        rows = db.execute("""SELECT id, mrn, full_name, date_of_birth, phone FROM patients
                             WHERE deleted = 0 AND merged_into_id IS NULL AND lower(full_name) = ?
                               AND COALESCE(date_of_birth, '') = COALESCE(?, '') AND phone = ? ORDER BY id""",
                          (r["k"], r["date_of_birth"], r["phone"])).fetchall()
        groups.append({"kind": "Same name + birth date + phone",
                       "key": f"{rows[0]['full_name']} · {rows[0]['date_of_birth'] or ''} · {rows[0]['phone']}",
                       "rows": rows})
    return groups


@bp.route("/<int:mid>/undo", methods=("POST",))
@requires("patient_merge", "merge")
def undo(mid):
    """Undo a merge: the moved rows go back to the duplicate and its record reopens. Fields the merge filled on
    the kept record stay filled, and later edits to the moved rows are kept."""
    db = get_db()
    m = db.execute("SELECT * FROM patient_merges WHERE id = ?", (mid,)).fetchone()
    if m is None:
        abort(404)
    back = url_for("merge.page")
    if "undone_at" in m.keys() and m["undone_at"]:
        raise RuleError("This merge was already undone.", back=back)
    keep, dup = _patient(db, m["keep_id"]), _patient(db, m["dup_id"])
    if keep is None or dup is None:
        raise RuleError("One of the records no longer exists.", back=back)
    if dup["merged_into_id"] != keep["id"]:
        raise RuleError(f"{dup['mrn']} is no longer merged into {keep['mrn']}.", back=back)
    reason = (request.form.get("reason") or "").strip()[:300]
    if not reason:
        raise RuleError("Enter why the merge is undone.", back=back)
    allowed = {(t, c) for t, c, _ in MOVE}
    n = 0
    for key, ids in (json.loads(m["moved"] or "{}")).items():
        table, col = key.split(".", 1)
        if (table, col) not in allowed or not ids:
            continue
        marks = ",".join("?" * len(ids))
        db.execute(f"UPDATE {table} SET {col} = ? WHERE id IN ({marks})", [dup["id"], *ids])
        n += len(ids)
    db.execute("""UPDATE patients SET deleted = 0, deleted_at = NULL, deleted_by = NULL, merged_into_id = NULL,
                  merged_at = NULL, merged_by = NULL, merge_reason = NULL WHERE id = ?""", (dup["id"],))
    db.execute("""UPDATE patient_merges SET undone_at = datetime('now', 'localtime'), undone_by = ?, undo_note = ?
                  WHERE id = ?""", (g.user["id"], reason, mid))
    audit("merge_undo", "patient", dup["id"], f"merge {mid}")
    db.commit()
    flash(f"Merge undone: {n} record(s) moved back to {dup['mrn']} and its record reopened.", "success")
    return redirect(back)


@bp.route("/", methods=("GET", "POST"))
@requires("patient_merge", "view")
def page():
    db = get_db()
    src = request.form if request.method == "POST" else request.args
    keep = _patient(db, src.get("keep", type=int)) or (by_mrn(db, src.get("keep_mrn")) if src.get("keep_mrn") else None)
    dup = _patient(db, src.get("dup", type=int)) or (by_mrn(db, src.get("dup_mrn")) if src.get("dup_mrn") else None)
    if request.method == "POST":
        require("patient_merge", "merge")
        back = url_for("merge.page", keep=keep["id"] if keep else None, dup=dup["id"] if dup else None)
        reason = request.form.get("reason", "").strip()[:300]
        if not reason:
            raise RuleError("Enter why the records are the same patient (e.g. identified by relative, same ID).", back=back)
        if request.form.get("confirm") != "1":
            raise RuleError("Tick that you checked both records are the same person: a merge can't be undone here.",
                            back=back)
        if keep is None or dup is None:
            raise RuleError("Choose both records (by MRN).", back=back)
        try:
            moved, warnings = merge(db, keep, dup, reason)
        except RuleError as e:
            e.back = back
            raise
        db.commit()
        flash(f"{dup['mrn']} ({dup['full_name']}) merged into {keep['mrn']} {keep['full_name']}: "
              f"{sum(len(v) for v in moved.values())} record(s) moved.", "success")
        for w in warnings:
            flash("Check: " + w, "warning")
        return redirect(url_for("patients.view", pid=keep["id"]))
    return render_template("patients/merge.html", keep=keep, dup=dup, keep_mrn=src.get("keep_mrn", ""),
                           dup_mrn=src.get("dup_mrn", ""), problems=problems(db, keep, dup) if keep and dup else [],
                           keep_counts=counts(db, keep["id"]) if keep else [], dup_counts=counts(db, dup["id"]) if dup else [],
                           candidates=candidates(db),
                           history=db.execute("""SELECT m.*, u.full_name AS by_name FROM patient_merges m
                                                 LEFT JOIN users u ON u.id = m.merged_by
                                                 ORDER BY m.id DESC LIMIT 20""").fetchall())
