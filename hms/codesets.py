"""National code sets (Saudi: NPHIES / CHI): SBS, SFDA, LOINC and the diagnosis coding system (ICD-10 / ICD-10-AM).

Master → *Code Sets* (blueprint `codesets` /master/code-sets, menu `code_sets` view / create / edit):
- Catalogues (`code_catalogue`: system, code, display, active; unique per system) are imported from the licensed lists
  as CSV / tab text (code, display – or columns picked by a header naming *code* and *display* / *description* /
  *name*); *update* rewrites displays, *replace* deactivates codes missing from the file. No format rule is applied:
  a code is valid when it is in the imported list.
- Codes on the masters, edited on their own forms: `services.sbs_code` (Service Master), `drug_items.sfda_code` (Item
  Master), `lab_parameters.loinc_code` (Diagnostics Setup → lab test parameters). `check(db, system, raw)`: once the
  system's catalogue has codes, the code must be an active one of them; while it is empty any code is accepted and
  shown as unverified, so mapping can start before the licensed list arrives.
- Coverage: active services without an SBS code, medicines without an SFDA code, active lab parameters without a LOINC
  code, and codes not (or no longer) in the catalogue.
- Diagnosis coding: `icd10_codes.code_system` (ICD-10 / ICD-10-AM, unique per system and code; the ICD-10 import picks
  the system) and `compliance_settings.diagnosis_code_system` – the EMR diagnosis picker offers only that system's codes
  (switching to ICD-10-AM needs its codes imported first); each saved diagnosis keeps its system
  (`encounter_diagnoses.code_system`).

Claims will need these codes copied onto bill lines (NPHIES phase); consultation fees and bed charges have no service
and so no SBS code yet.
"""
import csv
import io

from flask import Blueprint, flash, redirect, render_template, request, url_for

from .db import audit, get_db
from .errors import RuleError
from .modules import require, requires

SYSTEMS = {
    "SBS": {"label": "SBS – Saudi Billing System", "on": "Services (Service Master)",
            "table": "services", "column": "sbs_code"},
    "SFDA": {"label": "SFDA drug codes", "on": "Medicines (Item Master)", "table": "drug_items", "column": "sfda_code"},
    "LOINC": {"label": "LOINC", "on": "Lab test parameters (Diagnostics Setup)", "table": "lab_parameters",
              "column": "loinc_code"},
}
DX_SYSTEMS = ["ICD-10", "ICD-10-AM"]
MAX_IMPORT = 64 * 1024 * 1024  # a full LOINC table; a two-column extract is much smaller


def normalise(raw):
    return "".join((raw or "").split()).upper()[:40]


def catalogue_size(db, system):
    return db.execute("SELECT COUNT(*) FROM code_catalogue WHERE system = ? AND active = 1", (system,)).fetchone()[0]


def check(db, system, raw):
    """(code or None, error or None) for a code typed on a master form."""
    code = normalise(raw)
    if not code:
        return None, None
    if catalogue_size(db, system) and not db.execute(
            "SELECT 1 FROM code_catalogue WHERE system = ? AND code = ? AND active = 1", (system, code)).fetchone():
        return code, f"{system} code {code} is not in the imported {system} list (Master → Code Sets)."
    return code, None


def display_of(db, system, code):
    r = db.execute("SELECT display FROM code_catalogue WHERE system = ? AND code = ?", (system, code)).fetchone() if code else None
    return r["display"] if r else None


def diagnosis_system(db):
    r = db.execute("SELECT diagnosis_code_system FROM compliance_settings WHERE id = 1").fetchone()
    return (r[0] if r else None) or "ICD-10"


def read_rows(upload):
    """[(code, display)] from an uploaded CSV / tab file; a header row naming the columns picks them."""
    raw = upload.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    sample = text[:4096]
    delim = "\t" if sample.count("\t") > sample.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows, ci, di = [], 0, 1
    for i, row in enumerate(reader):
        if not row:
            continue
        low = [c.strip().lower() for c in row]
        codeish = [k for k, c in enumerate(low) if "code" in c or c.endswith(("_num", " num", "number")) or c in ("id", "num")]
        if i == 0 and codeish:  # a header row: pick the code and display columns by name
            ci = codeish[0]
            di = next((k for k, c in enumerate(low) if k != ci and any(w in c for w in ("display", "description", "name",
                                                                                         "long_common", "title"))),
                      1 if ci != 1 else 0)
            continue
        if len(row) <= max(ci, di):
            continue
        rows.append((row[ci], " ".join(row[di].split())[:300]))
    return rows


def coverage(db):
    out = {}
    for system, s in SYSTEMS.items():
        if system == "SBS":
            base = "FROM services v WHERE v.active = 1"
            label = "v.code || ' ' || v.name"
        elif system == "SFDA":
            base = "FROM drug_items v WHERE v.active = 1 AND v.item_type = 'Medicine'"
            label = "COALESCE(v.code || ' ', '') || v.brand_name"
        else:
            base = "FROM lab_parameters v JOIN services sv ON sv.id = v.service_id WHERE v.active = 1 AND sv.active = 1"
            label = "sv.name || ' – ' || v.name"
        col = f"v.{s['column']}"
        total = db.execute(f"SELECT COUNT(*) {base}").fetchone()[0]
        mapped = db.execute(f"SELECT COUNT(*) {base} AND {col} IS NOT NULL").fetchone()[0]
        missing = db.execute(f"SELECT v.id, {label} AS label {base} AND {col} IS NULL ORDER BY label LIMIT 50").fetchall()
        unknown = db.execute(f"""SELECT v.id, {label} AS label, {col} AS code {base} AND {col} IS NOT NULL
                                 AND NOT EXISTS (SELECT 1 FROM code_catalogue c WHERE c.system = ? AND c.code = {col}
                                                 AND c.active = 1) ORDER BY label LIMIT 50""", (system,)).fetchall()
        out[system] = {**s, "total": total, "mapped": mapped, "missing": missing, "unknown": unknown,
                       "catalogue": catalogue_size(db, system)}
    extra = []
    for title, table, order in (("Encounter types", "encounter_types", "sort_order, name"),
                                ("Bed categories", "ip_bed_categories", "rate, name")):
        tot = db.execute(f"SELECT COUNT(*) FROM {table} WHERE active = 1").fetchone()[0]
        mp = db.execute(f"SELECT COUNT(*) FROM {table} WHERE active = 1 AND sbs_code IS NOT NULL").fetchone()[0]
        extra.append({"label": title, "total": tot, "mapped": mp})
    out["SBS"]["extras"] = extra
    return out


bp = Blueprint("codesets", __name__, url_prefix="/master/code-sets")


@bp.route("/")
@requires("code_sets", "view")
def index():
    db = get_db()
    dx = {r["code_system"]: r["n"] for r in db.execute(
        "SELECT code_system, COUNT(*) AS n FROM icd10_codes WHERE active = 1 GROUP BY code_system")}
    return render_template("master/code_sets.html", cov=coverage(db), dx=dx, dx_system=diagnosis_system(db),
                           dx_systems=DX_SYSTEMS, show=request.args.get("show"))


@bp.route("/<system>/import", methods=("POST",))
@requires("code_sets", "create")
def import_catalogue(system):
    if system not in SYSTEMS:
        raise RuleError("Unknown code set.", back=url_for("codesets.index"))
    upload = request.files.get("file")
    if not upload or not upload.filename:
        raise RuleError("Choose a CSV or tab-separated file.", back=url_for("codesets.index"))
    db = get_db()
    have = {r["code"]: r for r in db.execute("SELECT code, display, active FROM code_catalogue WHERE system = ?", (system,))}
    update, replace = bool(request.form.get("update")), bool(request.form.get("replace"))
    new, changed, seen, skipped = [], [], set(), 0
    for raw, disp in read_rows(upload):
        code = normalise(raw)
        if not code or not disp or code in seen:
            skipped += 1
            continue
        seen.add(code)
        old = have.get(code)
        if old is None:
            new.append((system, code, disp))
        elif not old["active"] or (update and old["display"] != disp):
            changed.append((disp if update else old["display"], system, code))
    if not seen:
        raise RuleError("No codes found: the file needs a code and a display column.", back=url_for("codesets.index"))
    db.executemany("INSERT INTO code_catalogue (system, code, display) VALUES (?, ?, ?)", new)
    db.executemany("UPDATE code_catalogue SET display = ?, active = 1 WHERE system = ? AND code = ?", changed)
    retired = 0
    if replace:
        gone = [(system, c) for c, r in have.items() if c not in seen and r["active"]]
        db.executemany("UPDATE code_catalogue SET active = 0 WHERE system = ? AND code = ?", gone)
        retired = len(gone)
    audit("import", "code_catalogue", None, f"{system}: {len(new)} added, {len(changed)} updated, {retired} retired")
    db.commit()
    flash(f"{system} import: {len(new)} added, {len(changed)} updated" + (f", {retired} no longer in the list" if replace else "")
          + (f", {skipped} lines skipped." if skipped else "."), "success")
    return redirect(url_for("codesets.index"))


@bp.route("/settings", methods=("POST",))
@requires("code_sets", "edit")
def save_settings():
    db = get_db()
    system = request.form.get("diagnosis_code_system")
    if system not in DX_SYSTEMS:
        raise RuleError("Choose the diagnosis coding system.", back=url_for("codesets.index"))
    if not db.execute("SELECT 1 FROM icd10_codes WHERE code_system = ? AND active = 1", (system,)).fetchone():
        raise RuleError(f"Import the {system} codes first (Master → ICD-10 Codes → Import, system {system}): the "
                        "diagnosis picker would otherwise be empty.", back=url_for("codesets.index"))
    db.execute("UPDATE compliance_settings SET diagnosis_code_system = ? WHERE id = 1", (system,))
    audit("dx_code_system", "compliance_settings", 1, system)
    db.commit()
    flash(f"Diagnoses are now coded in {system}. Diagnoses already recorded keep their system.", "success")
    return redirect(url_for("codesets.index"))
