"""Nursing → Vitals.

After check-in, a nurse records the patient's vital signs on the encounter. Which vitals are on
the form comes from the **vital category** (Master → Vital Category, e.g. *General*, *Emergency*):
the category mapped to the encounter's type (OP / ER) and department is chosen by default and the
nurse can switch it. The triage level (1 resuscitation … 5 non-urgent) is recorded only with
categories that have triage (Emergency). The vitals themselves, their units and normal / critical
ranges are set up under Master → Vitals.

Vitals can be recorded more than once per visit; the latest set is shown to the doctor on the EMR
patient list and chart. Values outside the normal range are flagged (critical ones in red).
A set entered in error is soft-deleted and can be restored from Deleted Records."""
from datetime import date

from .db import finite_float
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .auth import safe_path
from .db import audit, get_db
from .holds import saves_for
from .modules import requires

bp = Blueprint("nursing", __name__, url_prefix="/nursing")

TRIAGE_LEVELS = {1: "1 – Resuscitation", 2: "2 – Emergent", 3: "3 – Urgent", 4: "4 – Less urgent",
                 5: "5 – Non-urgent"}
TABS = {"pending": "Vitals pending", "done": "Vitals done", "all": "All in clinic"}
ENCOUNTER_TYPES = {"OP": "Outpatient (OP)", "ER": "Emergency (ER)"}
INTAKE_USE = ["Never", "Former", "Current", "Unknown"]  # smoking, alcohol and substance use
INTAKE_ACTIVITY = ["Sedentary", "Light", "Moderate", "Active", "Unknown"]

# Built-in vitals, seeded once: code, name, short name, unit, type, decimals, accepted (min, max),
# normal (low, high), critical (low, high), options, abnormal options. Their codes drive the
# blood-pressure pair, °F entry of temperature and BMI.
# NEWS2 inputs (plan phase 53a): seeded with the others, added on older databases by add_ews_params.
EWS_PARAMS = [
    ("consciousness", "Consciousness (ACVPU)", "ACVPU", "", "select", 0, (None, None), (None, None), (None, None),
     "Alert|New confusion|Voice|Pain|Unresponsive", "New confusion|Voice|Pain|Unresponsive"),
    ("oxygen", "Air or oxygen", "O₂", "", "select", 0, (None, None), (None, None), (None, None), "Air|Oxygen", "Oxygen"),
]
BUILTIN = [
    ("bp_systolic", "Systolic BP", "SBP", "mmHg", "number", 0, (50, 300), (90, 139), (80, 180)),
    ("bp_diastolic", "Diastolic BP", "DBP", "mmHg", "number", 0, (20, 200), (60, 89), (None, 120)),
    ("pulse", "Pulse", "P", "/min", "number", 0, (20, 250), (60, 100), (40, 130)),
    ("temperature", "Temperature", "T", "°C", "number", 1, (30, 45), (36.1, 37.9), (35, 40)),
    ("resp_rate", "Respiratory rate", "RR", "/min", "number", 0, (4, 80), (12, 20), (8, 30)),
    ("spo2", "SpO₂", "SpO₂", "%", "number", 0, (50, 100), (95, None), (90, None)),
    *EWS_PARAMS,
    ("blood_sugar", "Blood sugar (random)", "RBS", "mg/dL", "number", 0, (10, 1000), (70, 180), (54, 400)),
    ("pain_score", "Pain score", "Pain", "/10", "number", 0, (0, 10), (None, 6), (None, None)),
    ("weight_kg", "Weight", "Wt", "kg", "number", 1, (0.3, 400), (None, None), (None, None)),
    ("height_cm", "Height", "Ht", "cm", "number", 1, (20, 250), (None, None), (None, None)),
    ("fall_risk", "Fall risk", "Fall risk", "", "select", 0, (None, None), (None, None), (None, None),
     "Low|Moderate|High", "Moderate|High"),
]
DEFAULT_CATEGORIES = [
    # name, triage, encounter type, default, codes
    ("General", 0, "OP", 1, ["bp_systolic", "bp_diastolic", "pulse", "temperature", "resp_rate", "spo2",
                             "consciousness", "oxygen",
                             "weight_kg", "height_cm", "blood_sugar", "pain_score", "fall_risk"]),
    ("Emergency", 1, "ER", 0, ["bp_systolic", "bp_diastolic", "pulse", "temperature", "resp_rate", "spo2",
                               "consciousness", "oxygen",
                               "blood_sugar", "pain_score", "weight_kg", "fall_risk"]),
]


def seed_vitals_master(db):
    if db.execute("SELECT 1 FROM vital_params LIMIT 1").fetchone():
        return
    for i, row in enumerate(BUILTIN, 1):
        code, name, short, unit, typ, dec, (lo, hi), (nlo, nhi), (clo, chi), *opts = row
        db.execute("""INSERT INTO vital_params (code, name, short_name, unit, input_type, decimals, min_value,
                          max_value, normal_low, normal_high, critical_low, critical_high, options,
                          abnormal_options, sort_order, builtin) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)""",
                   (code, name, short, unit, typ, dec, lo, hi, nlo, nhi, clo, chi,
                    opts[0] if opts else None, opts[1] if opts else None, i * 10))
    if db.execute("SELECT 1 FROM vital_categories LIMIT 1").fetchone():
        return
    ids = {r["code"]: r["id"] for r in db.execute("SELECT id, code FROM vital_params")}
    for i, (name, triage, etype, default, codes) in enumerate(DEFAULT_CATEGORIES, 1):
        cid = db.execute("""INSERT INTO vital_categories (name, triage, encounter_type, is_default, sort_order)
                            VALUES (?, ?, ?, ?, ?)""", (name, triage, etype, default, i * 10)).lastrowid
        db.executemany("INSERT INTO vital_category_params VALUES (?, ?)", [(cid, ids[c]) for c in codes])


def add_ews_params(db):
    """Databases seeded before phase 53a: add the NEWS2 inputs after SpO₂ and to every category that records both
    respiration rate and SpO₂. A code already present (built-in or the hospital's own) is left alone."""
    have = {r["code"] for r in db.execute("SELECT code FROM vital_params")}
    if not have:
        return
    spo2 = db.execute("SELECT sort_order FROM vital_params WHERE code = 'spo2'").fetchone()
    base = spo2["sort_order"] if spo2 else 60
    cats = [r[0] for r in db.execute("""SELECT cp.category_id FROM vital_category_params cp
                                        JOIN vital_params p ON p.id = cp.param_id
                                        WHERE p.code IN ('resp_rate', 'spo2') GROUP BY cp.category_id
                                        HAVING COUNT(*) = 2""")]
    for i, row in enumerate(EWS_PARAMS, 1):
        code, name, short, unit, typ, dec, (lo, hi), (nlo, nhi), (clo, chi), options, abnormal = row
        if code in have:
            continue
        pid = db.execute("""INSERT INTO vital_params (code, name, short_name, unit, input_type, decimals, min_value,
                                  max_value, normal_low, normal_high, critical_low, critical_high, options,
                                  abnormal_options, sort_order, builtin) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)""",
                         (code, name, short, unit, typ, dec, lo, hi, nlo, nhi, clo, chi, options, abnormal,
                          base + i)).lastrowid
        db.executemany("INSERT OR IGNORE INTO vital_category_params VALUES (?, ?)", [(c, pid) for c in cats])


def convert_old_vitals(db):
    """Sets recorded before the Vitals master kept their values in columns of `vitals`."""
    params = db.execute("SELECT id, code, input_type FROM vital_params WHERE builtin = 1").fetchall()
    cats = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM vital_categories")}
    for v in db.execute("""SELECT v.*, e.encounter_type FROM vitals v LEFT JOIN encounters e ON e.id = v.encounter_id
                           WHERE v.category_id IS NULL AND v.id NOT IN (SELECT vitals_id FROM vital_values)""").fetchall():
        for p in params:
            if p["code"] in v.keys() and v[p["code"]] is not None:  # NEWS2 inputs never had a column
                num = p["input_type"] == "number"
                db.execute("INSERT INTO vital_values (vitals_id, param_id, value_num, value_text) VALUES (?, ?, ?, ?)",
                           (v["id"], p["id"], v[p["code"]] if num else None, None if num else v[p["code"]]))
        emergency = v["triage_level"] is not None or v["encounter_type"] == "ER"
        db.execute("UPDATE vitals SET category_id = ? WHERE id = ?",
                   (cats.get("Emergency" if emergency else "General"), v["id"]))


# ---------------- master data ----------------

def all_params(db):
    if "vital_params" not in g:
        g.vital_params = {r["id"]: dict(r) for r in
                          db.execute("SELECT * FROM vital_params ORDER BY sort_order, id")}
    return g.vital_params


def opts(text):
    return [o.strip() for o in (text or "").split("|") if o.strip()]


def categories(db, include_id=None):
    return db.execute("SELECT * FROM vital_categories WHERE active = 1 OR id = ? ORDER BY sort_order, name",
                      (include_id or -1,)).fetchall()


def category_params(db, cid):
    return [dict(r) for r in db.execute(
        """SELECT p.* FROM vital_params p JOIN vital_category_params cp ON cp.param_id = p.id
           WHERE cp.category_id = ? AND p.active = 1 ORDER BY p.sort_order, p.id""", (cid,))]


def default_category(db, e):
    """The active category mapped most closely to the encounter's type and department."""
    best, best_score = None, None
    for c in categories(db):
        if c["encounter_type"] and c["encounter_type"] != e["encounter_type"]:
            continue
        if c["department_id"] and c["department_id"] != e["department_id"]:
            continue
        score = (bool(c["encounter_type"]) + bool(c["department_id"]), c["is_default"], -c["sort_order"])
        if best_score is None or score > best_score:
            best, best_score = c, score
    if best is None:
        best = db.execute("""SELECT * FROM vital_categories WHERE active = 1
                             ORDER BY is_default DESC, sort_order LIMIT 1""").fetchone()
    return best


# ---------------- values, flags, display ----------------

def to_number(raw, decimals):
    raw = (raw or "").strip().replace(",", ".")
    if not raw:
        return None
    try:
        value = finite_float(raw)
    except ValueError:
        return "bad"
    return int(round(value)) if not decimals else round(value, 1)


def flag(p, value):
    """'' (normal), 'high' / 'low', or 'critical' for a value of vital p."""
    if value is None:
        return ""
    if p["input_type"] == "select":
        return "high" if value in opts(p["abnormal_options"]) else ""
    if p["input_type"] != "number":
        return ""
    clo, chi, nlo, nhi = p["critical_low"], p["critical_high"], p["normal_low"], p["normal_high"]
    if (clo is not None and value < clo) or (chi is not None and value >= chi):
        return "critical"
    if nlo is not None and value < nlo:
        return "low"
    if nhi is not None and value > nhi:
        return "high"
    return ""


def fmt(p, value):
    if value is None:
        return ""
    if p["input_type"] == "number":
        return str(int(value)) if not p["decimals"] else f"{value:g}"
    return str(value)


def worst(*flags):
    return "critical" if "critical" in flags else next((f for f in flags if f), "")


def bmi(values):
    w, h = values.get("weight_kg"), values.get("height_cm")
    return round(w / (h / 100) ** 2, 1) if w and h else None


def shown_items(values, params):
    """Display items of a set, in master order: BP as one item, BMI after weight / height."""
    by_code = {p["code"]: p for p in params.values()}
    out, seen_wh = [], 0
    for p in sorted((by_code[c] for c in values if c in by_code), key=lambda p: (p["sort_order"], p["id"])):
        code, v = p["code"], values[p["code"]]
        if code == "bp_diastolic" and "bp_systolic" in values:
            continue
        if code == "bp_systolic" and "bp_diastolic" in values:
            d = by_code["bp_diastolic"]
            out.append({"code": "bp", "name": "Blood pressure", "short": "BP", "unit": p["unit"],
                        "value": f"{fmt(p, v)}/{fmt(d, values['bp_diastolic'])}",
                        "flag": worst(flag(p, v), flag(d, values["bp_diastolic"])), "order": p["sort_order"]})
            continue
        out.append({"code": code, "name": p["name"], "short": p["short_name"] or p["name"], "unit": p["unit"],
                    "value": fmt(p, v), "flag": flag(p, v), "order": p["sort_order"]})
        if code in ("weight_kg", "height_cm"):
            seen_wh += 1
            if seen_wh == 2 and bmi(values):  # after the later of weight and height
                out.append({"code": "bmi", "name": "BMI", "short": "BMI", "unit": "kg/m²",
                            "value": f"{bmi(values):g}", "flag": "", "order": p["sort_order"] + 0.5})
    return out


def enrich(db, rows):
    """Recorded sets as dicts with their values (`values` by code) and display items (`shown`)."""
    sets = [dict(r) for r in rows]
    if not sets:
        return sets
    params = all_params(db)
    marks = ",".join("?" * len(sets))
    vals = {}
    for r in db.execute(f"SELECT * FROM vital_values WHERE vitals_id IN ({marks})", [s["id"] for s in sets]):
        p = params.get(r["param_id"])
        if p:
            vals.setdefault(r["vitals_id"], {})[p["code"]] = \
                r["value_num"] if p["input_type"] == "number" else r["value_text"]
    for s in sets:
        s["values"] = vals.get(s["id"], {})
        s["shown"] = shown_items(s["values"], params)
        s["by_code"] = {i["code"]: i for i in s["shown"]}
        s["abnormal"] = sorted([(i["flag"], i["name"]) for i in s["shown"] if i["flag"]],
                               key=lambda x: x[0] != "critical")
    return sets


def vital_columns(sets):
    """Columns for a history table: every item shown in any of the sets, in master order."""
    cols = {}
    for s in sets:
        for i in s["shown"]:
            cols.setdefault(i["code"], (i["order"], i["short"], i["unit"]))
    return [(code, short, unit) for code, (_o, short, unit) in sorted(cols.items(), key=lambda kv: kv[1][0])]


@bp.app_context_processor
def helpers():
    return {"TRIAGE_LEVELS": TRIAGE_LEVELS, "vital_columns": vital_columns}


SET_SQL = """SELECT v.id, v.patient_id, v.encounter_id, v.recorded_at, v.triage_level, v.notes, v.recorded_by,
                    v.ews_score, v.ews_risk, v.ews_sepsis, v.ews_detail,
                    v.category_id, c.name AS category_name, u.full_name AS recorded_by_name, e.encounter_no
             FROM vitals v LEFT JOIN users u ON u.id = v.recorded_by LEFT JOIN encounters e ON e.id = v.encounter_id
             LEFT JOIN vital_categories c ON c.id = v.category_id"""


def latest_vitals(db, encounter_ids):
    """{encounter_id: latest recorded set}."""
    ids = [i for i in encounter_ids if i]
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    rows = db.execute(f"""{SET_SQL} WHERE v.encounter_id IN ({marks}) AND v.deleted = 0
                          ORDER BY v.recorded_at, v.id""", ids).fetchall()
    latest = {}
    for r in rows:
        latest[r["encounter_id"]] = r  # later rows overwrite earlier ones
    return {s["encounter_id"]: s for s in enrich(db, list(latest.values()))}


def patient_vitals(db, patient_id, limit=20):
    return enrich(db, db.execute(f"""{SET_SQL} WHERE v.patient_id = ? AND v.deleted = 0
                                     ORDER BY v.recorded_at DESC, v.id DESC LIMIT ?""", (patient_id, limit)).fetchall())


# ---------------- recording ----------------

def read_vitals(f, params, triage):
    """Validated values from the form for the category's vitals: ({param_id: value}, triage level,
    notes, errors). Temperature may be entered in °F."""
    values, errors, by_code, missing = {}, [], {}, []
    for p in params:
        raw = f.get(p["code"])
        label, unit = p["name"], p["unit"] or ""
        if p["input_type"] == "number":
            fahrenheit = p["code"] == "temperature" and f.get("temp_unit") == "F"
            v = to_number(raw, 1 if fahrenheit else p["decimals"])
            if fahrenheit and v not in (None, "bad"):
                v = round((v - 32) * 5 / 9, 1)
            lo, hi = p["min_value"], p["max_value"]
            if v == "bad":
                errors.append(f"{label} must be a number.")
                v = None
            elif v is not None and ((lo is not None and v < lo) or (hi is not None and v > hi)):
                rng = (f"between {lo:g} and {hi:g}" if lo is not None and hi is not None
                       else f"at least {lo:g}" if lo is not None else f"at most {hi:g}")
                errors.append(f"{label} must be {rng} {unit}".rstrip() +
                              (" (after converting from °F)." if fahrenheit else "."))
                v = None
        elif p["input_type"] == "select":
            v = (raw or "").strip() or None
            if v and v not in opts(p["options"]):
                errors.append(f"Choose a valid {label.lower()}.")
                v = None
        else:
            v = (raw or "").strip()[:200] or None
        if v is not None:
            values[p["id"]] = v
            by_code[p["code"]] = v
        elif p["is_mandatory"] and not (raw or "").strip():
            missing.append((p["code"], label))
    codes = {p["code"] for p in params}
    bp_codes = ("bp_systolic", "bp_diastolic")
    pair = [p for p in params if p["code"] in bp_codes]
    if len(pair) == 2 and any(p["is_mandatory"] for p in pair) and any(by_code.get(c) is None for c in bp_codes):
        # one "Blood pressure" entry, where the pair is on the form
        at = next((i for i, (c, _l) in enumerate(missing) if c in bp_codes), None)
        if at is None:
            order = [p["code"] for p in params]
            at = sum(1 for c, _l in missing if order.index(c) < order.index("bp_systolic"))
        missing = [m for m in missing if m[0] not in bp_codes]
        missing.insert(at, ("bp", "Blood pressure"))
    if missing:
        errors.append(f"Required: {', '.join(label for _c, label in missing)}.")
    if {"bp_systolic", "bp_diastolic"} <= codes:
        sys_, dia = by_code.get("bp_systolic"), by_code.get("bp_diastolic")
        if (sys_ is None) != (dia is None) and not errors:
            errors.append("Enter both systolic and diastolic blood pressure.")
        if sys_ and dia and dia >= sys_:
            errors.append("Diastolic pressure must be lower than systolic.")
    level = f.get("triage_level", type=int) if triage else None
    if level is not None and level not in TRIAGE_LEVELS:
        errors.append("Choose a valid triage level.")
    notes = f.get("notes", "").strip()[:500] or None
    if not errors and not values and not level:
        errors.append("Enter at least one vital sign" + (" or the triage level." if triage else "."))
    return values, level, notes, errors


def day_encounters(db, day, doctor_id=None):
    """(doctor filter, the day's non-cancelled encounters) for nursing worklists; doctors see their own."""
    where, params = ["date(e.encounter_at) = ?", "e.status != 'Cancelled'", "p.deleted = 0", "e.encounter_type != 'IP'"], [day]
    if g.user["role"] == "doctor":
        doctor_id = g.user["doctor_id"] or -1
    if doctor_id:
        where.append("e.doctor_id = ?")
        params.append(doctor_id)
    encs = db.execute(
        f"""SELECT e.*, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, p.allergies,
                   d.full_name AS doctor_name
            FROM encounters e JOIN patients p ON p.id = e.patient_id JOIN doctors d ON d.id = e.doctor_id
            WHERE {' AND '.join(where)}
            ORDER BY e.status != 'Open', e.encounter_at""", params).fetchall()
    return doctor_id, encs


@bp.route("/")
@requires("nursing_triage", "view")
def index():
    from .encounters import doctors_list
    if request.args.get("view") == "ip":
        from .ipd import nursing_inpatients
        return nursing_inpatients("nursing.index", "Vitals")
    db = get_db()
    day = request.args.get("date", date.today().isoformat())
    tab = request.args.get("tab") if request.args.get("tab") in TABS else "pending"
    doctor_id, encs = day_encounters(db, day, request.args.get("doctor_id", type=int))
    vit = latest_vitals(db, [e["id"] for e in encs])
    groups = {"pending": [e for e in encs if e["id"] not in vit and e["status"] == "Open"],
              "done": [e for e in encs if e["id"] in vit],
              "all": list(encs)}
    return render_template("nursing/index.html", rows=groups[tab], vit=vit, tab=tab, tabs=TABS,
                           counts={k: len(v) for k, v in groups.items()}, day=day, doctor_id=doctor_id,
                           doctors=doctors_list(), is_today=day == date.today().isoformat())


@bp.route("/encounter/<int:eid>", methods=("GET", "POST"))
@saves_for("visit")
@requires("nursing_triage", "view")
def record(eid):
    from .encounters import get_encounter
    from .modules import require
    e = get_encounter(eid)
    db = get_db()
    form = {"temp_unit": "C"}
    src = request.form if request.method == "POST" else request.args
    cat = None
    cid = src.get("category_id", type=int)
    if cid:
        cat = db.execute("SELECT * FROM vital_categories WHERE id = ? AND active = 1", (cid,)).fetchone()
    cat = cat or default_category(db, e)
    params = category_params(db, cat["id"]) if cat else []
    if request.method == "POST":
        require("nursing_triage", "create")
        if e["status"] != "Open":
            flash("Vitals can only be recorded while the encounter is open.", "error")
            return redirect(url_for("nursing.record", eid=eid))
        if cat is None:
            abort(400)
        values, level, notes, errors = read_vitals(request.form, params, cat["triage"])
        if errors:
            for msg in errors:
                flash(msg, "error")
            form = request.form.to_dict()
        else:
            vid = db.execute("""INSERT INTO vitals (patient_id, encounter_id, category_id, triage_level, notes,
                                    recorded_by) VALUES (?, ?, ?, ?, ?, ?)""",
                             (e["patient_id"], eid, cat["id"], level, notes, g.user["id"])).lastrowid
            for pid, v in values.items():
                num = isinstance(v, (int, float))
                db.execute("INSERT INTO vital_values (vitals_id, param_id, value_num, value_text) VALUES (?, ?, ?, ?)",
                           (vid, pid, v if num else None, None if num else v))
            audit("create", "vitals", vid)
            from .ews import score_set
            alert = score_set(db, vid)  # NEWS2 and sepsis screen; an alert for the doctor when it calls for one
            db.commit()
            saved = enrich(db, [db.execute(f"{SET_SQL} WHERE v.id = ?", (vid,)).fetchone()])[0]
            bad = [name for fl, name in saved["abnormal"] if fl == "critical"]
            ews = ""
            if saved["ews_score"] is not None:
                ews = f" NEWS2 {saved['ews_score']} ({saved['ews_risk']} risk)."
            if saved["ews_sepsis"]:
                ews += " Sepsis screen positive."
            if alert:
                ews += " The doctor has been alerted – escalate as per the early-warning response."
            flash(f"Vitals recorded for {e['patient_name']}." + ews +
                  (f" Critical: {', '.join(bad)} – inform the doctor." if bad else ""),
                  "error" if bad or alert else "success")
            return redirect(safe_path(request.form.get("next"), url_for("nursing.index")))
    history = patient_vitals(db, e["patient_id"])
    from .allergies import (TYPES as ALLERGY_TYPES, SEVERITIES, REACTIONS, allergy_check, class_options,
                            patient_allergies)
    return render_template("nursing/record.html", e=e, form=form, history=history, cat=cat, params=params,
                           cats=categories(db, cat["id"] if cat else None), opts=opts,
                           triage_levels=TRIAGE_LEVELS, next_url=src.get("next", ""),
                           intake=intake_for(db, eid), marital=marital_options(), use=INTAKE_USE,
                           activity=INTAKE_ACTIVITY, intake_allergies=patient_allergies(db, e["patient_id"]),
                           allergy_nka=allergy_check(db, e["patient_id"]),
                           allergy_types=ALLERGY_TYPES, severities=SEVERITIES, reactions=REACTIONS,
                           allergy_classes=class_options(db),
                           allergy_generics=[r[0] for r in db.execute(
                               "SELECT name FROM drug_generics WHERE active = 1 ORDER BY name")])


def intake_for(db, eid):
    """The visit's structured personal / social history (one row per encounter)."""
    return db.execute("""SELECT i.*, u.full_name AS recorded_by_name FROM nursing_intake i
                         LEFT JOIN users u ON u.id = i.recorded_by WHERE i.encounter_id = ?""", (eid,)).fetchone()


def marital_options():
    from .fields import lookups
    return lookups().get("marital_status", [])


@bp.route("/encounter/<int:eid>/call", methods=("POST",))
@saves_for("visit")
@requires("nursing_triage", "create")
def call_token(eid):
    """A nurse calls the patient to the doctor, without needing the EMR consult privilege."""
    from .encounters import call_token as record_call, get_encounter
    e = get_encounter(eid)
    if e["status"] != "Open":
        flash("Only patients with an open encounter can be called.", "error")
    else:
        db = get_db()
        message = record_call(db, e)
        db.commit()
        flash(message, "success")
    return redirect(safe_path(request.form.get("next"), url_for("nursing.record", eid=eid)))


@bp.route("/encounter/<int:eid>/allergy", methods=("POST",))
@saves_for("visit")
@requires("nursing_triage", "create")
def add_allergy(eid):
    """Record an allergy from the nursing intake, using the EMR allergy engine."""
    from . import allergies
    from .encounters import get_encounter
    e = get_encounter(eid)
    if e["status"] == "Cancelled":
        flash("This encounter is cancelled.", "error")
        return redirect(url_for("nursing.record", eid=eid))
    db = get_db()
    saved, messages = allergies.save_allergy(db, e["patient_id"], request.form)
    if saved:
        db.commit()
    for m in messages:
        flash(m, "success" if saved else "error")
    return redirect(safe_path(request.form.get("next"), url_for("nursing.record", eid=eid)))


@bp.route("/encounter/<int:eid>/nka", methods=("POST",))
@saves_for("visit")
@requires("nursing_triage", "create")
def set_nka(eid):
    """Record or clear “no known allergies” from the nursing intake."""
    from . import allergies
    from .encounters import get_encounter
    e = get_encounter(eid)
    if e["status"] == "Cancelled":
        flash("This encounter is cancelled.", "error")
        return redirect(url_for("nursing.record", eid=eid))
    db = get_db()
    saved, message = allergies.save_nka(db, e["patient_id"], bool(request.form.get("clear")))
    if saved:
        db.commit()
    flash(message, "success" if saved else "error")
    return redirect(safe_path(request.form.get("next"), url_for("nursing.record", eid=eid)))


@bp.route("/encounter/<int:eid>/intake", methods=("POST",))
@saves_for("visit")
@requires("nursing_triage", "create")
def save_intake(eid):
    """Save (or update) the visit's structured personal and social history."""
    from .encounters import get_encounter
    e = get_encounter(eid)
    if e["status"] == "Cancelled":
        flash("This encounter is cancelled.", "error")
        return redirect(url_for("nursing.record", eid=eid))
    db = get_db()
    f = request.form
    use = {k: f.get(k, "").strip() for k in ("smoking", "alcohol", "substance_use")}
    activity, marital = f.get("activity", "").strip(), f.get("marital_status", "").strip()
    occupation, notes = f.get("occupation", "").strip()[:100], f.get("social_notes", "").strip()[:500]
    errors = []
    if any(v and v not in INTAKE_USE for v in use.values()):
        errors.append("Choose a valid smoking, alcohol or substance-use status.")
    if activity and activity not in INTAKE_ACTIVITY:
        errors.append("Choose a valid activity level.")
    if marital and marital not in marital_options():
        errors.append("Choose a valid marital status.")
    if errors:
        for msg in errors:
            flash(msg, "error")
        return redirect(safe_path(request.form.get("next"), url_for("nursing.record", eid=eid)))
    vals = (marital or None, occupation or None, use["smoking"] or None, use["alcohol"] or None,
            use["substance_use"] or None, activity or None, notes or None)
    old = intake_for(db, eid)
    if old:
        db.execute("""UPDATE nursing_intake SET marital_status = ?, occupation = ?, smoking = ?, alcohol = ?,
                      substance_use = ?, activity = ?, social_notes = ?, updated_by = ?,
                      updated_at = datetime('now', 'localtime') WHERE id = ?""",
                   (*vals, g.user["id"], old["id"]))
        audit("edit", "nursing_intake", old["id"])
    else:
        nid = db.execute("""INSERT INTO nursing_intake (encounter_id, patient_id, marital_status, occupation, smoking,
                            alcohol, substance_use, activity, social_notes, recorded_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (eid, e["patient_id"], *vals, g.user["id"])).lastrowid
        audit("create", "nursing_intake", nid)
    db.commit()
    flash("Personal and social history recorded.", "success")
    return redirect(safe_path(request.form.get("next"), url_for("nursing.record", eid=eid)))


@bp.route("/admission/<int:aid>/arrived", methods=("POST",))
@saves_for("admission")
@requires("nursing_triage", "create")
def arrived(aid):
    from .ipd import mark_arrived
    return redirect(mark_arrived(aid))


@bp.route("/admission/<int:aid>/orders", methods=("POST",))
@saves_for("admission")
@requires("nursing_triage", "create")
def execute_orders(aid):
    from .ipd import execute_admission_orders
    return redirect(execute_admission_orders(aid, request.form.getlist("order_id", type=int)))


@bp.route("/admission/<int:aid>/transfer-request", methods=("POST",))
@requires("nursing_triage", "create")
def transfer_request(aid):
    from .ipd.transfers import create_from_nursing
    return create_from_nursing(aid)


@bp.route("/transfer-request/<int:tid>/cancel", methods=("POST",))
@requires("nursing_triage", "create")
def cancel_transfer(tid):
    from .ipd.transfers import cancel_from_nursing
    return cancel_from_nursing(tid)


@bp.route("/vitals/<int:vid>/delete", methods=("POST",))
@requires("nursing_triage", "delete")
def delete(vid):
    from .encounters import get_encounter
    from .recycle import soft_delete
    db = get_db()
    v = db.execute("SELECT * FROM vitals WHERE id = ? AND deleted = 0", (vid,)).fetchone()
    if v is None:
        abort(404)
    if v["encounter_id"]:
        get_encounter(v["encounter_id"])  # scope check
    from .ews import set_deleted
    set_deleted(db, vid)  # its early-warning alert goes; the alerts it superseded re-open
    soft_delete(db, "vitals", vid)
    db.commit()
    flash("Vitals removed (entered in error). They can be restored from Master → Deleted Records.", "success")
    return redirect(url_for("nursing.record", eid=v["encounter_id"]) if v["encounter_id"] else url_for("nursing.index"))
