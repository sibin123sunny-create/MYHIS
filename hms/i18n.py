"""Interface language (phase 55): a small translation layer, no extra library.

Texts are written in English in the templates and looked up in a catalogue keyed by that English text
(`hms/translations/ar.json`). A text missing from the catalogue shows in English, so a page is never blank.

Jinja globals:
- `tr("Home")` – the text in the user's language; `tr("Hello %(name)s", name=n)` fills in values;
- `ar("Bill no.")` – always the Arabic text (English if not translated);
- `bi("Bill no.")` – both, Arabic first ("رقم الفاتورة · Bill no."), for patient-facing prints, which don't change
  with the language of whoever prints them;
- `lang()`, `text_dir()` – "en" / "ar" and "ltr" / "rtl" for `<html lang dir>`.

The language is the user's (`users.language`, set on My account); before sign-in it is the one chosen on the
sign-in page (`session["lang"]`), and that choice is kept as the user's language when they sign in.
The Arabic catalogue is a draft: the hospital reviews it (`flask --app hms i18n-missing` lists English texts used
in templates that still have no Arabic).
"""
import json
import os
import re
from datetime import date

import click
from flask import Blueprint, flash, g, redirect, request, session, url_for

LANGUAGES = {"en": "English", "ar": "العربية"}
RTL = {"ar"}
DEFAULT = "en"

_HERE = os.path.dirname(__file__)
CATALOGUE_DIR = os.path.join(_HERE, "translations")

AR_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر",
             "نوفمبر", "ديسمبر"]

_catalogues = {}


def catalogue(code):
    """{English: translation} for a language (loaded once)."""
    if code not in _catalogues:
        path = os.path.join(CATALOGUE_DIR, f"{code}.json")
        data = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                data = {k: v for k, v in json.load(f).items() if not k.startswith("_") and v}
        _catalogues[code] = data
    return _catalogues[code]


def lang():
    """The current request's language code."""
    if "lang" not in g:
        code = None
        user = g.get("user")
        if user is not None and "language" in user.keys():
            code = user["language"]
        if not code:
            code = session.get("lang")
        g.lang = code if code in LANGUAGES else DEFAULT
    return g.lang


def text_dir(code=None):
    return "rtl" if (code or lang()) in RTL else "ltr"


def _fill(text, kw):
    if not kw:
        return text
    try:
        return text % kw
    except (KeyError, ValueError, TypeError):
        return text


def translate(text, code, **kw):
    if code != "en":
        text = catalogue(code).get(text, text)
    return _fill(text, kw)


def tr(text, **kw):
    """text in the current user's language."""
    return translate(text, lang(), **kw)


def ar(text, **kw):
    return translate(text, "ar", **kw)


def bi(text, **kw):
    """Arabic · English (English alone when there is no Arabic yet)."""
    a, e = ar(text, **kw), _fill(text, kw)
    return e if a == e else f"{a} · {e}"


def nice_date(value, code=None):
    """'14 Dec 2026', or '14 ديسمبر 2026' in Arabic (Western digits, Gregorian calendar)."""
    if not value:
        return ""
    try:
        d = value if isinstance(value, date) else date.fromisoformat(str(value)[:10])
    except ValueError:
        return value
    if (code or lang()) == "ar":
        return f"{d.day:02d} {AR_MONTHS[d.month - 1]} {d.year}"
    return d.strftime("%d %b %Y")


def time12(value, code=None):
    """'02:30 PM', or '02:30 م' in Arabic."""
    if not value:
        return ""
    try:
        h, m = int(value[:2]), int(value[3:5])
    except (ValueError, TypeError):
        return value
    hh = h % 12 or 12
    if (code or lang()) == "ar":
        return f"{hh:02d}:{m:02d} {'م' if h >= 12 else 'ص'}"
    return f"{hh:02d}:{m:02d} {'PM' if h >= 12 else 'AM'}"


# --- choosing the language ---------------------------------------------------------------
bp = Blueprint("i18n", __name__)


@bp.route("/language", methods=("POST",))
def set_language():
    """Public (also on the sign-in page): signed in → the user's language (audited); else this browser's session."""
    code = request.form.get("language", "")
    back = request.form.get("next", "")
    from .auth import safe_path
    back = safe_path(back, url_for("dashboard.index") if g.get("user") else url_for("auth.login"))
    if code not in LANGUAGES:
        flash("Unknown language.", "error")
        return redirect(back)
    session["lang"] = code
    if g.get("user") is None:
        session["lang_chosen"] = True  # picked on the sign-in page: becomes the user's language at sign-in
    else:
        from .db import audit, get_db
        db = get_db()
        if g.user["language"] != code:
            db.execute("UPDATE users SET language = ? WHERE id = ?", (code, g.user["id"]))
            audit("set_language", "user", g.user["id"], code)
            db.commit()
    g.pop("lang", None)
    return redirect(back)


def adopt_session_language(db, user):
    """At sign-in: the language picked on the sign-in page becomes the user's language. Returns the user's code."""
    code = session.get("lang") if session.get("lang_chosen") else None
    if code in LANGUAGES and user["language"] != code:
        db.execute("UPDATE users SET language = ? WHERE id = ?", (code, user["id"]))
        from .db import audit
        audit("set_language", "user", user["id"], code)
        return code
    return user["language"] or DEFAULT


# --- the catalogue's coverage ------------------------------------------------------------
LITERAL = re.compile(r"""\b(?:tr|bi|ar|L)\(\s*(?P<q>["'])(?P<text>.+?)(?P=q)\s*[,)]""")


def template_texts(root=None):
    """{English text: [template files]} of every tr("…") / bi("…") / ar("…") / L("…") literal in the templates."""
    root = root or os.path.join(_HERE, "templates")
    found = {}
    for folder, _dirs, files in os.walk(root):
        for name in files:
            if not name.endswith(".html"):
                continue
            path = os.path.join(folder, name)
            with open(path, encoding="utf-8") as f:
                for m in LITERAL.finditer(f.read()):
                    found.setdefault(m.group("text"), []).append(os.path.relpath(path, root).replace("\\", "/"))
    return found


def module_texts():
    """Menu titles, descriptions, groups and labels from modules.MODULES (translated where they are shown)."""
    from .modules import MODULES
    out = set()
    for mod in MODULES.values():
        out.update(x for x in (mod.get("title"), mod.get("desc")) if x)
        for item in mod.get("menu", []):
            out.update(x for x in (item.get("label"), item.get("group")) if x)
            out.update(ch["label"] for ch in item.get("children", []) if ch.get("label"))
    return out


def variable_texts():
    """Texts passed to tr() / bi() through a variable (not seen by template_texts)."""
    from .ipd.summary import SECTIONS
    from .privacy import LEGAL_BASES
    return {label for _k, label, *_ in SECTIONS} | set(LEGAL_BASES)


def missing(code="ar"):
    cat = catalogue(code)
    texts = set(template_texts()) | module_texts() | variable_texts()
    return sorted(t for t in texts if t not in cat)


def pin_lang(code):
    """Fix the language for the rest of this request (patient prints: English layout, bilingual labels, English dates,
    whoever prints them). Returns '' so a template can call it inline."""
    g.lang = code if code in LANGUAGES else DEFAULT
    return ""


def name_ar(mrn):
    """The patient's Arabic full name (registration fields), for bilingual prints; '' when not recorded."""
    if not mrn:
        return ""
    from .db import get_db
    row = get_db().execute("SELECT full_name_ar FROM patients WHERE mrn = ?", (mrn,)).fetchone()
    return (row["full_name_ar"] or "") if row else ""


def register(app):
    app.register_blueprint(bp)
    app.jinja_env.globals.update(tr=tr, ar=ar, bi=bi, lang=lang, text_dir=text_dir, LANGUAGES=LANGUAGES,
                                 name_ar=name_ar, pin_lang=pin_lang)
    app.jinja_env.filters["nice_date"] = nice_date
    app.jinja_env.filters["time12"] = time12

    @app.cli.command("i18n-missing")
    @click.option("--lang", "code", default="ar", show_default=True)
    def i18n_missing(code):
        """List interface texts that have no translation yet."""
        rows = missing(code)
        for t in rows:
            click.echo(t)
        click.echo(f"{len(rows)} text(s) without a translation in {code}.json", err=True)
