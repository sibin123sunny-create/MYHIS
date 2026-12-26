"""Master → Templates: forms for doctor EMR entry, nurses notes, discharge summaries, …

A template has a type (who fills it in and where), a visit type (ALL / OP / ER), optional gender and
age limits, and options: *Verification required* (the note waits for someone else to verify it),
*Claim submission applicable* (the note supports an insurance claim) and *CopyNote required* (the
previous note of the same template can be copied in).

A template is made of **main headings**. Each heading is laid out in the designer from *Header*
lines and *Rows* of form elements (Input, Abbreviation, Checkbox, Radio, Combo, Label, Date,
DateTime, Time, Image, RichText) and has its own gender / age limits and *Confidential* flag
(confidential headings are shown only to the author and users with the Confidential privilege).
The layout is stored as JSON on the heading; filled notes copy it (see clinical_notes.py)."""
import json
import re
import secrets
from datetime import date
from html import escape
from html.parser import HTMLParser

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from . import site_masters
from .auth import login_required
from .db import audit, get_db
from .modules import requires

bp = Blueprint("formtemplates", __name__, url_prefix="/master/templates")

TYPES = {"doctor": "EMR Doctor Template", "nurse": "Nurses Notes", "discharge": "Discharge Summary",
         "procedure": "Procedure Note", "consent": "Consent Form"}
FILLED_IN = {"doctor": "emr", "discharge": "emr", "procedure": "emr", "nurse": "nursing", "consent": "nursing"}
VISIT_TYPES = {"ALL": "ALL", "OP": "Outpatient (OP)", "ER": "Emergency (ER)", "IP": "Inpatient (IP)"}
GENDERS = ["Male", "Female", "Other", "Unknown"]
AGE_UNITS = ["Days", "Months", "Years"]
ELEMENTS = {"input": "Input", "abbreviation": "Abbreviation", "checkbox": "Checkbox", "radio": "Radio",
            "combo": "Combo", "label": "Label", "date": "Date", "datetime": "DateTime", "time": "Time",
            "image": "Image", "richtext": "RichText"}
WITH_OPTIONS = {"checkbox", "radio", "combo"}
MAX_COLS = 4
MAX_IMAGE = 1_400_000  # characters of a data: URL (about 1 MB of image)
ID_RE = re.compile(r"e[a-z0-9]{3,24}")
IMAGE_RE = re.compile(r"data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+")
DATE_RE = {"date": re.compile(r"\d{4}-\d{2}-\d{2}"), "time": re.compile(r"\d{2}:\d{2}"),
           "datetime": re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")}


def new_id():
    return "e" + secrets.token_hex(5)


# ---------------- rich text ----------------

class _Sanitizer(HTMLParser):
    """Keeps text and a few formatting tags, drops every attribute, script and style."""
    ALLOWED = {"b", "strong", "i", "em", "u", "br", "p", "div", "ul", "ol", "li"}
    VOID = {"br"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in self.ALLOWED and not self.skip:
            self.out.append(f"<{tag}>")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(self.skip - 1, 0)
        elif tag in self.ALLOWED and tag not in self.VOID and not self.skip:
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(escape(data))


def sanitize_html(html):
    p = _Sanitizer()
    p.feed((html or "")[:40000])
    p.close()
    out = "".join(p.out).strip()
    return "" if re.fullmatch(r"(<[^>]+>|\s|&nbsp;)*", out) else out


# ---------------- layout ----------------

def _opts(raw):
    if isinstance(raw, str):
        raw = raw.split("|")
    return list(dict.fromkeys(str(o).strip()[:100] for o in (raw or []) if str(o).strip()))[:50]


def clean_layout(raw, taken=()):
    """Validated layout from the designer's JSON. Returns (layout, errors). Element ids are kept
    unique, also against `taken` (the ids of the template's other headings)."""
    errors, seen = [], set(taken)
    try:
        blocks = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return [], ["The layout could not be read."]
    if not isinstance(blocks, list):
        return [], ["The layout could not be read."]
    layout = []
    for b in blocks[:200]:
        if not isinstance(b, dict):
            continue
        if b.get("t") == "header":
            text = str(b.get("text") or "").strip()[:200]
            if not text:
                errors.append("Every header needs its text.")
            layout.append({"t": "header", "text": text})
            continue
        cols = []
        for el in (b.get("cols") or [])[:MAX_COLS]:
            if not isinstance(el, dict) or el.get("type") not in ELEMENTS:
                continue
            typ = el["type"]
            eid = str(el.get("id") or "")
            if not ID_RE.fullmatch(eid) or eid in seen:
                eid = new_id()
            seen.add(eid)
            c = {"id": eid, "type": typ, "label": str(el.get("label") or "").strip()[:200]}
            name = c["label"] or ELEMENTS[typ]
            if typ == "label":
                c["text"] = str(el.get("text") or "").strip()[:1000]
                if not c["text"]:
                    errors.append("Every label element needs its text.")
            else:
                c["required"] = bool(el.get("required")) and typ != "image"
                if not c["label"]:
                    errors.append(f"Give every {ELEMENTS[typ]} element a caption.")
            if typ in ("input", "abbreviation"):
                c["placeholder"] = str(el.get("placeholder") or "").strip()[:100]
            if typ in WITH_OPTIONS:
                c["options"] = _opts(el.get("options"))
                need = 1 if typ == "checkbox" else 2
                if len(c["options"]) < need:
                    errors.append(f"“{name}”: give at least {need} option{'s' if need > 1 else ''}.")
            if typ == "abbreviation":
                pairs = []
                for p in (el.get("abbr") or [])[:200]:
                    if isinstance(p, (list, tuple)) and len(p) == 2:
                        short, full = str(p[0]).strip()[:20], str(p[1]).strip()[:300]
                        if short and full and " " not in short:
                            pairs.append([short, full])
                c["abbr"] = pairs
            if typ == "image":
                img = str(el.get("image") or "")
                if not img:
                    errors.append(f"“{name}”: upload the image (e.g. a body diagram to mark on).")
                elif len(img) > MAX_IMAGE or not IMAGE_RE.fullmatch(img):
                    errors.append(f"“{name}”: the image must be a PNG, JPEG or WebP of at most 1 MB.")
                    img = ""
                c["image"] = img
            cols.append(c)
        if cols:
            layout.append({"t": "row", "cols": cols})
    return layout, list(dict.fromkeys(errors))


def elements(layout):
    for b in layout:
        if b["t"] == "row":
            yield from b["cols"]


# ---------------- gender / age limits ----------------

def age_in(dob, unit, today=None):
    today = today or date.today()
    months = (today.year - dob.year) * 12 + today.month - dob.month - (today.day < dob.day)
    return {"Days": (today - dob).days, "Months": months, "Years": months // 12}[unit]


def applies(limits, gender, dob):
    """Whether a template or heading with gender / age limits applies to the patient.
    A patient without a date of birth passes the age limits."""
    genders = [x for x in (limits["genders"] or "").split("|") if x]
    if genders and (gender or "Unknown") not in genders:
        return False
    try:
        born = date.fromisoformat(dob) if dob else None
    except ValueError:
        born = None
    if born:
        if limits["age_from"] is not None and age_in(born, limits["age_from_unit"] or "Years") < limits["age_from"]:
            return False
        if limits["age_to"] is not None and age_in(born, limits["age_to_unit"] or "Years") > limits["age_to"]:
            return False
    return True


def limits_text(x):
    parts = []
    if x["genders"]:
        parts.append(", ".join(x["genders"].split("|")))
    if x["age_from"] is not None or x["age_to"] is not None:
        lo = f"{x['age_from']} {x['age_from_unit'].lower()}" if x["age_from"] is not None else ""
        hi = f"{x['age_to']} {x['age_to_unit'].lower()}" if x["age_to"] is not None else ""
        parts.append(f"age {lo} – {hi}" if lo and hi else f"age from {lo}" if lo else f"age up to {hi}")
    return " · ".join(parts)


def read_limits(f, errors):
    """genders / age_* columns from the gender and age toggles of a form."""
    d = {"genders": None, "age_from": None, "age_from_unit": None, "age_to": None, "age_to_unit": None}
    if f.get("gender_on"):
        chosen = [x for x in GENDERS if x in f.getlist("genders")]
        if not chosen:
            errors.append("Tick the genders, or switch the gender limit off.")
        d["genders"] = "|".join(chosen) or None
    if f.get("age_on"):
        for end in ("from", "to"):
            raw = f.get(f"age_{end}", "").strip()
            if raw:
                if not raw.isdigit():
                    errors.append("Age limits must be whole numbers.")
                    continue
                d[f"age_{end}"] = int(raw)
                d[f"age_{end}_unit"] = f.get(f"age_{end}_unit") if f.get(f"age_{end}_unit") in AGE_UNITS else "Years"
        if d["age_from"] is None and d["age_to"] is None:
            errors.append("Enter the age from and/or to, or switch the age limit off.")
        elif d["age_from"] is not None and d["age_to"] is not None and \
                _in_days(d["age_from"], d["age_from_unit"]) > _in_days(d["age_to"], d["age_to_unit"]):
            errors.append("The age from is above the age to.")
    return d


def _in_days(n, unit):
    return n * {"Days": 1, "Months": 30.44, "Years": 365.25}[unit]


# ---------------- loading ----------------

def headings(db, tid, active_only=False):
    rows = db.execute(f"""SELECT * FROM form_headings WHERE template_id = ? {'AND active = 1' if active_only else ''}
                          ORDER BY sort_order, id""", (tid,)).fetchall()
    out = []
    for r in rows:
        h = dict(r)
        h["layout"] = json.loads(h["layout"] or "[]")
        out.append(h)
    return out


def get_template(db, tid):
    t = db.execute("SELECT * FROM form_templates WHERE id = ?", (tid,)).fetchone()
    if t is None:
        abort(404)
    return t


def structure_for(db, t, gender, dob):
    """The template's active headings that apply to the patient, as stored in a note."""
    return [{"id": h["id"], "heading": h["heading"], "confidential": h["confidential"], "layout": h["layout"]}
            for h in headings(db, t["id"], active_only=True) if applies(h, gender, dob)]


def available(db, kind, e):
    """Active templates of the kind ('emr' or 'nursing') for the encounter's patient and visit type."""
    here = site_masters.current("form_templates", "t", site_masters.place(db, e))
    rows = db.execute(f"SELECT t.* FROM form_templates t WHERE t.active = 1 AND t.visit_type IN ('ALL', ?) AND {here} ORDER BY t.name",
                      (e["encounter_type"],)).fetchall()
    return [t for t in rows if FILLED_IN.get(t["template_type"]) == kind and applies(t, e["gender"], e["date_of_birth"])]


# ---------------- seed ----------------

def _el(typ, label="", **kw):
    return {"id": new_id(), "type": typ, "label": label, **kw}


def seed_templates(db):
    if db.execute("SELECT 1 FROM form_templates LIMIT 1").fetchone():
        return
    examples = [
        ("General OPD Consultation", "doctor", [
            ("History", [
                {"t": "header", "text": "Presenting complaint"},
                {"t": "row", "cols": [_el("abbreviation", "History of present illness",
                                          placeholder="Type c/o, h/o, k/c/o … and a space to expand",
                                          abbr=[["c/o", "complains of"], ["h/o", "history of"],
                                                ["k/c/o", "known case of"], ["x", "for"]], required=True)]},
                {"t": "row", "cols": [_el("checkbox", "Past history",
                                          options=["Diabetes", "Hypertension", "Asthma", "Heart disease", "None"])]},
                {"t": "row", "cols": [_el("combo", "Smoking", options=["Never", "Former", "Current"]),
                                      _el("combo", "Alcohol", options=["Never", "Occasional", "Regular"])]},
            ]),
            ("Examination", [
                {"t": "row", "cols": [_el("radio", "General condition", options=["Good", "Fair", "Poor"]),
                                      _el("combo", "Consciousness", options=["Alert", "Drowsy", "Unresponsive"])]},
                {"t": "row", "cols": [_el("input", "CVS"), _el("input", "RS")]},
                {"t": "row", "cols": [_el("input", "Abdomen"), _el("input", "CNS")]},
            ]),
            ("Assessment & plan", [
                {"t": "row", "cols": [_el("input", "Provisional diagnosis", required=True)]},
                {"t": "row", "cols": [_el("richtext", "Plan")]},
                {"t": "row", "cols": [_el("date", "Follow-up date")]},
            ]),
        ]),
        ("Nursing Progress Note", "nurse", [
            ("Nursing note", [
                {"t": "row", "cols": [_el("datetime", "Date & time", required=True),
                                      _el("combo", "Shift", options=["Morning", "Evening", "Night"])]},
                {"t": "row", "cols": [_el("checkbox", "Patient condition",
                                          options=["Comfortable", "In pain", "Anxious", "Drowsy"])]},
                {"t": "row", "cols": [_el("abbreviation", "Notes", placeholder="pt, nad … expand with a space",
                                          abbr=[["pt", "patient"], ["nad", "no abnormality detected"],
                                                ["inf", "informed"]])]},
            ]),
        ]),
    ]
    for name, typ, heads in examples:
        tid = db.execute("INSERT INTO form_templates (name, template_type) VALUES (?, ?)", (name, typ)).lastrowid
        for i, (heading, layout) in enumerate(heads, 1):
            db.execute("INSERT INTO form_headings (template_id, heading, layout, sort_order) VALUES (?, ?, ?, ?)",
                       (tid, heading, json.dumps(layout), i * 10))


ROUND_NOTE = "Daily Round Note"


def seed_round_note(db):
    """The doctor's daily round note for inpatients (added once; edited like any template afterwards)."""
    if db.execute("SELECT 1 FROM form_templates WHERE lower(name) = lower(?)", (ROUND_NOTE,)).fetchone():
        return
    heads = [
        ("Subjective", [
            {"t": "row", "cols": [_el("abbreviation", "Overnight events and complaints",
                                      placeholder="Type c/o, h/o, nad … and a space to expand",
                                      abbr=[["c/o", "complains of"], ["h/o", "history of"],
                                            ["nad", "no acute distress"], ["uneventful", "uneventful night"]],
                                      required=True)]},
        ]),
        ("Objective", [
            {"t": "row", "cols": [_el("radio", "General condition", options=["Good", "Fair", "Poor", "Critical"]),
                                  _el("combo", "Consciousness", options=["Alert", "Drowsy", "Unresponsive"])]},
            {"t": "row", "cols": [_el("input", "CVS"), _el("input", "RS")]},
            {"t": "row", "cols": [_el("input", "Abdomen"), _el("input", "CNS")]},
            {"t": "row", "cols": [_el("input", "Investigations reviewed")]},
        ]),
        ("Assessment & plan", [
            {"t": "row", "cols": [_el("combo", "Progress", options=["Improving", "Stable", "Worsening"], required=True),
                                  _el("combo", "Diet", options=["Normal", "Soft", "Liquid", "NBM", "Diabetic"])]},
            {"t": "row", "cols": [_el("richtext", "Plan")]},
            {"t": "row", "cols": [_el("combo", "Discharge planning",
                                      options=["Not yet", "Likely in 24–48 hours", "Fit for discharge"])]},
        ]),
    ]
    tid = db.execute("INSERT INTO form_templates (name, template_type, visit_type) VALUES (?, 'doctor', 'IP')",
                     (ROUND_NOTE,)).lastrowid
    for i, (heading, layout) in enumerate(heads, 1):
        db.execute("INSERT INTO form_headings (template_id, heading, layout, sort_order) VALUES (?, ?, ?, ?)",
                   (tid, heading, json.dumps(layout), i * 10))


# ---------------- master pages ----------------

@bp.route("/")
@login_required
def index():
    db = get_db()
    cond, at = site_masters.at_filter(db, "form_templates", "t")
    rows = db.execute(f"""SELECT t.*,
                                  (SELECT COUNT(*) FROM form_headings h WHERE h.template_id = t.id AND h.active = 1) AS heads,
                                  (SELECT COUNT(*) FROM clinical_notes n WHERE n.template_id = t.id AND n.deleted = 0) AS used
                               FROM form_templates t {'WHERE ' + cond if cond else ''} ORDER BY t.active DESC, t.template_type, t.name""").fetchall()
    return render_template("master/form_templates.html", rows=rows, types=TYPES, visit_types=VISIT_TYPES,
                           limits_text=limits_text, at=at)


@bp.route("/<int:tid>/version", methods=("GET", "POST"))
@requires("form_templates", "view")
def version(tid):
    """The template again for some locations: there it is offered instead of the common one (stage SM-2)."""
    db = get_db()
    t = get_template(db, tid)

    def copy(name):
        new = site_masters.copy_row(db, "form_templates", tid, name=name, updated_at=None)
        for h in db.execute("SELECT id FROM form_headings WHERE template_id = ? ORDER BY sort_order, id", (tid,)).fetchall():
            site_masters.copy_row(db, "form_headings", h["id"], template_id=new)  # the element ids stay: *Copy previous note* works across versions
        return new
    return site_masters.version_page(db, "form_templates", "form_templates", t, url_for("formtemplates.edit", tid=tid), copy, "form_template",
                                     lambda new: url_for("formtemplates.edit", tid=new))


def _template_form(f, errors):
    d = {"name": f.get("name", "").strip()[:120], "template_type": f.get("template_type", ""),
         "visit_type": f.get("visit_type", "ALL"),
         "verification_required": 1 if f.get("verification_required") else 0,
         "claim_applicable": 1 if f.get("claim_applicable") else 0, "copy_note": 1 if f.get("copy_note") else 0,
         "active": 1 if f.get("active") else 0}
    if not d["name"]:
        errors.append("Template name is required.")
    if d["template_type"] not in TYPES:
        errors.append("Choose the template type.")
    if d["visit_type"] not in VISIT_TYPES:
        errors.append("Choose the visit type.")
    d.update(read_limits(f, errors))
    return d


@bp.route("/new", methods=("GET", "POST"), defaults={"tid": 0})
@bp.route("/<int:tid>", methods=("GET", "POST"))
@login_required
def edit(tid):
    db = get_db()
    t = dict(get_template(db, tid)) if tid else None
    if request.method == "POST":
        if not _may_save(db, tid):
            abort(403)
        f = request.form
        ids, errors = site_masters.read_sites(db, "form_templates", tid or None, "form_templates", "edit" if tid else "create")
        d = _template_form(f, errors)
        if d["active"] and not errors:
            errors += site_masters.clashes(db, "form_templates", tid or None, ids)
        if d["name"] and db.execute("SELECT 1 FROM form_templates WHERE lower(name) = lower(?) AND id != ?",
                                    (d["name"], tid or -1)).fetchone():
            errors.append("A template with this name already exists.")
        adding = f.get("action") == "add_heading"
        heading = f.get("main_heading", "").strip()[:150]
        if adding and not heading:
            errors.append("Enter the main heading to add.")
        if errors:
            for msg in errors:
                flash(msg, "error")
            t = {**(t or {}), **d, "id": tid}
        else:
            if tid:
                db.execute(f"UPDATE form_templates SET {', '.join(k + ' = ?' for k in d)}, updated_at = datetime('now', 'localtime') "
                           "WHERE id = ?", [*d.values(), tid])
                audit("update", "form_template", tid)
            else:
                d["created_by"] = g.user["id"]
                tid = db.execute(f"INSERT INTO form_templates ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "form_template", tid)
            site_masters.save_sites(db, "form_templates", tid, ids, "form_template")
            if adding:
                nxt = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM form_headings WHERE template_id = ?",
                                 (tid,)).fetchone()[0]
                hid = db.execute("INSERT INTO form_headings (template_id, heading, sort_order) VALUES (?, ?, ?)",
                                 (tid, heading, nxt)).lastrowid
                audit("create", "form_heading", hid)
                db.commit()
                return redirect(url_for("formtemplates.heading", tid=tid, hid=hid))
            db.commit()
            flash("Template saved.", "success")
            return redirect(url_for("formtemplates.edit", tid=tid))
    if t is None:
        t = {"id": 0, "active": 1, "visit_type": "ALL", "template_type": "doctor"}
    heads = headings(db, tid) if tid else []
    return render_template("master/form_template.html", t=t, tid=tid, heads=heads, types=TYPES,
                           visit_types=VISIT_TYPES, genders=GENDERS, age_units=AGE_UNITS, limits_text=limits_text,
                           can_save=_may_save(db, tid))


def _may_save(db, tid):
    if tid:
        return site_masters.may_change(db, "form_templates", tid, "form_templates")
    return site_masters.may_add(db, "form_templates")


@bp.route("/<int:tid>/heading/<int:hid>", methods=("GET", "POST"))
@login_required
def heading(tid, hid):
    db = get_db()
    t = get_template(db, tid)
    h = db.execute("SELECT * FROM form_headings WHERE id = ? AND template_id = ?", (hid, tid)).fetchone()
    if h is None:
        abort(404)
    h = dict(h)
    h["layout"] = json.loads(h["layout"] or "[]")
    if request.method == "POST":
        site_masters.require_change(db, "form_templates", tid, "form_templates")
        f = request.form
        errors = []
        taken = {el["id"] for other in headings(db, tid) if other["id"] != hid for el in elements(other["layout"])}
        layout, layout_errors = clean_layout(f.get("layout", "[]"), taken)
        errors += layout_errors
        d = {"heading": f.get("heading", "").strip()[:150], "confidential": 1 if f.get("confidential") else 0,
             "active": 1 if f.get("active") else 0}
        if not d["heading"]:
            errors.append("The heading is required.")
        d.update(read_limits(f, errors))
        if not layout and not errors:
            errors.append("Add at least one row with a form element.")
        h.update(d)
        h["layout"] = layout or h["layout"]
        if errors:
            for msg in errors:
                flash(msg, "error")
            try:  # keep what the user designed, even when it isn't valid yet
                h["layout"] = json.loads(f.get("layout", "[]"))
            except ValueError:
                pass
        else:
            db.execute(f"UPDATE form_headings SET {', '.join(k + ' = ?' for k in d)}, layout = ? WHERE id = ?",
                       [*d.values(), json.dumps(layout), hid])
            db.execute("UPDATE form_templates SET updated_at = datetime('now', 'localtime') WHERE id = ?", (tid,))
            audit("update", "form_heading", hid)
            db.commit()
            flash(f"Heading “{d['heading']}” saved.", "success")
            if f.get("then") == "close":
                return redirect(url_for("formtemplates.edit", tid=tid))
            return redirect(url_for("formtemplates.heading", tid=tid, hid=hid))
    return render_template("master/form_heading.html", t=t, h=h, elements=ELEMENTS, genders=GENDERS,
                           age_units=AGE_UNITS, max_cols=MAX_COLS, types=TYPES,
                           can_save=_may_save(db, tid))


@bp.route("/<int:tid>/heading/<int:hid>/delete", methods=("POST",))
@login_required
def delete_heading(tid, hid):
    db = get_db()
    site_masters.require_change(db, "form_templates", tid, "form_templates")
    h = db.execute("SELECT * FROM form_headings WHERE id = ? AND template_id = ?", (hid, tid)).fetchone()
    if h is None:
        abort(404)
    db.execute("DELETE FROM form_headings WHERE id = ?", (hid,))  # notes keep their own copy of the layout
    audit("delete", "form_heading", hid)
    db.commit()
    flash(f"Heading “{h['heading']}” removed.", "success")
    return redirect(url_for("formtemplates.edit", tid=tid))


@bp.route("/<int:tid>/heading/<int:hid>/move", methods=("POST",))
@login_required
def move_heading(tid, hid):
    db = get_db()
    site_masters.require_change(db, "form_templates", tid, "form_templates")
    ids = [h["id"] for h in headings(db, tid)]
    if hid not in ids:
        abort(404)
    i = ids.index(hid)
    j = i - 1 if request.form.get("dir") == "up" else i + 1
    if 0 <= j < len(ids):
        ids[i], ids[j] = ids[j], ids[i]
        db.executemany("UPDATE form_headings SET sort_order = ? WHERE id = ?", [(n * 10, x) for n, x in enumerate(ids, 1)])
        db.commit()
    return redirect(url_for("formtemplates.edit", tid=tid))


@bp.route("/<int:tid>/preview")
@login_required
def preview(tid):
    db = get_db()
    t = get_template(db, tid)
    heads = [h for h in headings(db, tid) if h["active"]]
    return render_template("master/form_preview.html", t=t, heads=heads, types=TYPES, limits_text=limits_text)
