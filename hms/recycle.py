"""Soft delete for every kind of record, and Master → Deleted Records to restore them.

Nothing is ever removed from the database. Deleting a record sets its `deleted` column to 1
(with `deleted_at` and `deleted_by`) and the application hides it; setting `deleted` back to 0,
from Deleted Records or directly in the database, shows it again.

To make a new kind of record deletable: add it to DELETABLE, delete it with `soft_delete()`,
and add `deleted = 0` to the queries that list or open it.
"""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import requires

bp = Blueprint("recycle", __name__, url_prefix="/master/deleted")

# kind -> table, label, SQL for a short description of the row (alias t), and the patient it belongs to.
DELETABLE = {
    "patient": {
        "table": "patients", "label": "Patient",
        "title": "t.mrn || ' – ' || t.full_name",
        "detail": "COALESCE(t.phone, '')",
        "patient": "t.id",
    },
    "patient_document": {
        "table": "patient_documents", "label": "Identification document",
        "title": "COALESCE(t.doc_type, 'Document') || ' ' || COALESCE(t.doc_value, '')",
        "detail": "CASE WHEN t.doc_valid_to IS NOT NULL THEN 'valid to ' || t.doc_valid_to ELSE '' END",
        "patient": "t.patient_id",
    },
    "patient_photo": {
        "table": "patient_photos", "label": "Patient photo",
        "title": "'Photo'", "detail": "''",
        "patient": "t.patient_id",
    },
    "patient_insurance": {
        "table": "patient_insurance", "label": "Insurance",
        "title": "COALESCE(t.ins_company, t.ins_tpa, 'Insurance') || COALESCE(' · ' || t.ins_policy_number, '')",
        "detail": "COALESCE(t.ins_plan, '')",
        "patient": "t.patient_id",
    },
    "medication": {
        "table": "medications", "label": "Medication",
        "title": "t.drug || COALESCE(' ' || t.dose, '')",
        "detail": "COALESCE(t.frequency, '') || CASE WHEN t.status = 'Stopped' THEN ' · stopped' ELSE '' END",
        "patient": "t.patient_id",
    },
    "med_administration": {
        "table": "med_administrations", "label": "Medication dose (MAR)",
        "title": "(SELECT m.drug FROM medications m WHERE m.id = t.medication_id) || ' ' || t.scheduled_at",
        "detail": "t.status",
        "patient": "(SELECT a.patient_id FROM admissions a WHERE a.id = t.admission_id)",
    },
    "dental_image": {
        "table": "dental_images", "label": "Dental image",
        "title": "t.kind || COALESCE(' · teeth ' || t.teeth, '')",
        "detail": "t.taken_on",
        "patient": "t.patient_id",
    },
    "io_entry": {
        "table": "io_entries", "label": "Intake / output entry",
        "title": "t.direction || ' ' || t.category || ' ' || t.volume_ml || ' mL'",
        "detail": "t.measured_at",
        "patient": "(SELECT a.patient_id FROM admissions a WHERE a.id = t.admission_id)",
    },
    "vitals": {
        "table": "vitals", "label": "Vital signs",
        "title": "'Vitals ' || t.recorded_at",
        "detail": "COALESCE((SELECT group_concat(COALESCE(p.short_name, p.name) || ' ' || "
                  "COALESCE(x.value_text, x.value_num), ' · ') FROM vital_values x "
                  "JOIN vital_params p ON p.id = x.param_id WHERE x.vitals_id = t.id), '')",
        "patient": "t.patient_id",
    },
    "assessment": {
        "table": "assessments", "label": "Vital template (assessment)",
        "title": "t.template_name || ' ' || t.recorded_at",
        "detail": "'Score ' || t.total_score || COALESCE(' · ' || t.result, '')",
        "patient": "t.patient_id",
    },
    "clinical_note": {
        "table": "clinical_notes", "label": "Clinical note (template)",
        "title": "t.template_name || ' ' || t.recorded_at",
        "detail": "t.status",
        "patient": "t.patient_id",
    },
    "clinical_report": {
        "table": "clinical_reports", "label": "Clinical report",
        "title": "t.report_type || ': ' || t.title",
        "detail": "t.report_date",
        "patient": "t.patient_id",
    },
}
SOFT_DELETE_COLUMNS = [("deleted", "INTEGER NOT NULL DEFAULT 0"), ("deleted_at", "TEXT"),
                       ("deleted_by", "INTEGER REFERENCES users(id)")]


def ensure_columns(db):
    """Add deleted / deleted_at / deleted_by to every deletable table (run by db.migrate)."""
    for spec in DELETABLE.values():
        have = {r["name"] for r in db.execute(f"PRAGMA table_info({spec['table']})")}
        for col, typ in SOFT_DELETE_COLUMNS:
            if col not in have:
                db.execute(f"ALTER TABLE {spec['table']} ADD COLUMN {col} {typ}")
        db.execute(f"CREATE INDEX IF NOT EXISTS idx_{spec['table']}_deleted ON {spec['table']}(deleted)")


def soft_delete(db, kind, row_id):
    user = g.get("user")
    db.execute(f"""UPDATE {DELETABLE[kind]['table']} SET deleted = 1, deleted_at = datetime('now', 'localtime'),
                   deleted_by = ? WHERE id = ? AND deleted = 0""", (user["id"] if user else None, row_id))
    audit("delete", kind, row_id)


def delete_photo(db, pid, photo):
    """Keep a removed or replaced patient photo (the file stays on disk) as a deleted record."""
    if photo:
        rid = db.execute("INSERT INTO patient_photos (patient_id, photo) VALUES (?, ?)", (pid, photo)).lastrowid
        soft_delete(db, "patient_photo", rid)


def restore(db, kind, row_id):
    if kind == "patient_photo":  # put the photo back on the patient; a current photo is kept as deleted
        row = db.execute("SELECT * FROM patient_photos WHERE id = ?", (row_id,)).fetchone()
        current = db.execute("SELECT photo FROM patients WHERE id = ?", (row["patient_id"],)).fetchone()["photo"]
        delete_photo(db, row["patient_id"], current)
        db.execute("UPDATE patients SET photo = ? WHERE id = ?", (row["photo"], row["patient_id"]))
    db.execute(f"""UPDATE {DELETABLE[kind]['table']} SET deleted = 0, deleted_at = NULL, deleted_by = NULL
                   WHERE id = ?""", (row_id,))
    audit("restore", kind, row_id)


def deleted_rows(kind_filter=None):
    parts = []
    for kind, s in DELETABLE.items():
        if kind_filter and kind != kind_filter:
            continue
        parts.append(f"""
            SELECT '{kind}' AS kind, t.id, {s['title']} AS title, {s['detail']} AS detail,
                   t.deleted_at AS deleted_at, u.full_name AS deleted_by_name,
                   p.id AS patient_id, p.mrn, p.full_name AS patient_name, p.deleted AS patient_deleted
            FROM {s['table']} t
            LEFT JOIN users u ON u.id = t.deleted_by
            LEFT JOIN patients p ON p.id = {s['patient']}
            WHERE t.deleted = 1""")
    return get_db().execute(" UNION ALL ".join(parts) + " ORDER BY deleted_at DESC LIMIT 500").fetchall()


@bp.route("/")
@requires("recycle_bin", "view")
def index():
    kind = request.args.get("kind") if request.args.get("kind") in DELETABLE else None
    counts = {k: get_db().execute(f"SELECT COUNT(*) FROM {s['table']} WHERE deleted = 1").fetchone()[0]
              for k, s in DELETABLE.items()}
    return render_template("recycle/index.html", rows=deleted_rows(kind), kind=kind, kinds=DELETABLE,
                           counts=counts)


@bp.route("/restore", methods=("POST",))
@requires("recycle_bin", "restore")
def restore_view():
    kind = request.form.get("kind")
    row_id = request.form.get("id", type=int)
    if kind not in DELETABLE or not row_id:
        abort(404)
    db = get_db()
    row = db.execute(f"SELECT * FROM {DELETABLE[kind]['table']} WHERE id = ? AND deleted = 1",
                     (row_id,)).fetchone()
    if row is None:
        abort(404)
    if kind == "patient" and row["merged_into_id"]:
        flash("This record was merged into another patient: it can't be restored (its visits and records moved).",
              "error")
        return redirect(url_for("recycle.index"))
    restore(db, kind, row_id)
    db.commit()
    msg = f"{DELETABLE[kind]['label']} restored."
    if kind != "patient":
        pat = db.execute("SELECT deleted, full_name FROM patients WHERE id = ?", (row["patient_id"],)).fetchone()
        if pat and pat["deleted"]:
            msg += f" It stays hidden until the patient {pat['full_name']} is restored too."
    flash(msg, "success")
    return redirect(url_for("recycle.index", kind=request.form.get("back_kind") or None))


@bp.route("/photo/<int:row_id>")
@requires("recycle_bin", "view")
def photo(row_id):
    """Preview of a deleted patient photo."""
    import os
    from flask import current_app, send_from_directory
    row = get_db().execute("SELECT photo FROM patient_photos WHERE id = ?", (row_id,)).fetchone()
    if row is None:
        abort(404)
    return send_from_directory(current_app.config["UPLOAD_DIR"], os.path.basename(row["photo"]))
