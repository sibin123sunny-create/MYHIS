"""IVF consent forms. Assisted reproduction needs written, informed consent before each step, signed by the people it
concerns (both partners for treatment, transfer, freezing and donor gametes; the woman for egg retrieval; the donor
for donation), witnessed and counselled by a doctor.

IVF Management → Consent Forms holds one editable template per kind (title, text with placeholders, required or not);
editing the text raises its version. On a cycle (or a donor) a consent is *prepared* – the text is copied with the
names filled in, so a later template change never alters it – then printed, signed on paper and *recorded as signed*
(date, signers ticked, witness, doctor, optional scan of the signed copy). A signed consent can be *withdrawn* with a
reason. While a required consent is not signed, its step is refused:

  egg retrieval   – treatment + retrieval (+ donor_use when donors are used)
  IUI insemination – iui (+ donor_use)          FET thaw – fet
  embryo transfer – transfer (no more embryos than agreed)
  freezing        – cryo                         donor made eligible – donor"""
import os
import secrets
from datetime import date

from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template, request, send_from_directory,
                   url_for)

from .db import audit, get_db
from .errors import RuleError
from .modules import can, require, requires

bp = Blueprint("ivfconsent", __name__, url_prefix="/ivf/consents")
master = Blueprint("ivfconsentforms", __name__, url_prefix="/ivf/consent-forms")

FILE_EXT = {"pdf", "jpg", "jpeg", "png", "webp"}
SIGNERS = {"female": "Female partner", "male": "Male partner", "donor": "Donor"}
# kind: (default title, signers, default text)
KINDS = {
    "treatment": ("Consent for IVF / ICSI treatment", ("female", "male"),
                  "We, {female} ({female_mrn}) and {male} ({male_mrn}), couple {couple_no}, consent to {cycle_type} "
                  "treatment in cycle {cycle_no} under {doctor}. The procedures, success rates, risks (including ovarian "
                  "hyperstimulation and multiple pregnancy), alternatives and costs have been explained to us and our "
                  "questions answered. We understand that we may withdraw this consent at any time before the embryos "
                  "are transferred."),
    "retrieval": ("Consent for egg retrieval and anaesthesia", ("female",),
                  "I, {female} ({female_mrn}), consent to transvaginal ultrasound-guided egg retrieval under sedation / "
                  "anaesthesia in cycle {cycle_no}. The risks of bleeding, infection, injury to nearby organs and of the "
                  "anaesthesia have been explained to me."),
    "transfer": ("Consent for embryo transfer", ("female", "male"),
                 "We, {female} and {male}, consent to the transfer of no more than {embryos_max} embryo(s) in cycle "
                 "{cycle_no}. The risk of multiple pregnancy rises with each embryo transferred and has been explained to us."),
    "cryo": ("Consent for embryo freezing and storage", ("female", "male"),
             "We, {female} and {male}, consent to the freezing of our surplus embryos from cycle {cycle_no} and their "
             "storage for {storage_years} year(s). We understand that frozen embryos may not survive thawing, that "
             "storage must be renewed in writing, and that our written instructions apply in the event of death, "
             "separation or the end of the storage period."),
    "donor_use": ("Consent for treatment with donor eggs / sperm", ("female", "male"),
                  "We, {female} and {male}, consent to treatment in cycle {cycle_no} with donor gametes ({donors}). We "
                  "understand that the donor is anonymous, that we accept any child born as our own legal child, and "
                  "that the donor has no rights or duties towards the child."),
    "iui": ("Consent for intrauterine insemination (IUI)", ("female", "male"),
            "We, {female} and {male}, consent to intrauterine insemination in cycle {cycle_no} with {sperm}. The "
            "procedure, its success rate and risks (including multiple pregnancy) have been explained to us."),
    "fet": ("Consent for frozen embryo thaw and transfer", ("female", "male"),
            "We, {female} and {male}, consent to the thawing of our frozen embryos and their transfer in cycle "
            "{cycle_no}. We understand that some embryos may not survive thawing."),
    "donor": ("Donor's consent to donate", ("donor",),
              "I, donor {donor_code}, consent to donate my {gamete} for the treatment of others. I understand that my "
              "identity is kept confidential, that I have no rights or duties towards any child born, that I may "
              "withdraw this consent until my gametes are used, and that my screening results may be used to decide "
              "my eligibility."),
}
EXTRA = {"transfer": ("embryos_max", "Embryos agreed (max)", 1, 3), "cryo": ("storage_years", "Storage period (years)", 1, 10)}


def seed_templates(db):
    """One template per kind, on first start (later kinds are added when missing)."""
    for kind, (title, _s, body) in KINDS.items():
        db.execute("INSERT OR IGNORE INTO ivf_consent_templates (kind, title, body) VALUES (?, ?, ?)", (kind, title, body))


def template(db, kind, row=None):
    """The text in force: the version of the record's location (stage SM-2), else the common one."""
    from .consent_versions import local_text
    return local_text(db, "IVF", kind, row) or common_template(db, kind)


def common_template(db, kind):
    return db.execute("SELECT * FROM ivf_consent_templates WHERE kind = ?", (kind,)).fetchone()


def cycle_kinds(c):
    """The consent kinds that apply to a cycle, in the order they are usually signed."""
    if c["cycle_type"] == "IUI":
        kinds = ["iui"]
    elif c["cycle_type"] == "FET":
        kinds = ["fet", "transfer", "cryo"]
    else:
        kinds = ["treatment", "retrieval", "transfer", "cryo"]
    if c["egg_donor_id"] or c["sperm_donor_id"]:
        kinds.insert(1, "donor_use")
    return kinds


def signed(db, kind, cycle_id=None, donor_id=None, include_expired=False):
    """The latest signed consent of this kind that is still valid (`valid_until` today or later, or no end)."""
    col, val = ("cycle_id", cycle_id) if cycle_id else ("donor_id", donor_id)
    valid = "" if include_expired else "AND (valid_until IS NULL OR valid_until >= date('now', 'localtime'))"
    return db.execute(f"""SELECT * FROM ivf_consents WHERE kind = ? AND {col} = ? AND status = 'Signed' {valid}
                          ORDER BY id DESC LIMIT 1""", (kind, val)).fetchone()


def valid_until(db, x, signed_on):
    """End of a consent's validity: cryo storage = signed + storage years; else the form's `valid_days`; else None."""
    if x["kind"] == "cryo" and x["storage_years"]:
        try:
            return signed_on.replace(year=signed_on.year + x["storage_years"]).isoformat()
        except ValueError:  # 29 Feb
            return signed_on.replace(year=signed_on.year + x["storage_years"], day=28).isoformat()
    t = template(db, x["kind"], x)
    if t is not None and t["valid_days"]:
        from datetime import timedelta
        return (signed_on + timedelta(days=t["valid_days"])).isoformat()
    return None


def require_signed(db, kinds, cycle_id=None, donor_id=None, back=None):
    """Refuse the step while a required consent of these kinds is not signed."""
    missing = []
    for k in kinds:
        t = template(db, k)
        if t is not None and t["required"] and not signed(db, k, cycle_id, donor_id):
            old = signed(db, k, cycle_id, donor_id, include_expired=True)
            missing.append(t["title"] + (f" (the signed one expired on {old['valid_until']})" if old else ""))
    if missing:
        raise RuleError("Signed consent needed first: " + "; ".join(missing) + " (prepare, print and record it under "
                        "Consents).", back=back)


def consents(db, cycle_id=None, donor_id=None):
    col, val = ("cycle_id", cycle_id) if cycle_id else ("donor_id", donor_id)
    return db.execute(f"""SELECT x.*, d.full_name AS doctor_name, u.full_name AS recorded_by_name
                          FROM ivf_consents x LEFT JOIN doctors d ON d.id = x.doctor_id
                          LEFT JOIN users u ON u.id = x.recorded_by WHERE x.{col} = ? ORDER BY x.id""", (val,)).fetchall()


def consent_panel(db, kinds, cycle_id=None, donor_id=None):
    """[{kind, template, latest consent}] for the cycle / donor page."""
    rows = consents(db, cycle_id, donor_id)
    out = []
    for k in kinds:
        mine = [r for r in rows if r["kind"] == k]
        out.append({"kind": k, "template": template(db, k), "latest": mine[-1] if mine else None, "history": mine[:-1],
                    "signers": KINDS[k][1], "extra": EXTRA.get(k)})
    return out


def render_body(text, values):
    class Safe(dict):
        def __missing__(self, key):
            return "{" + key + "}"
    return text.format_map(Safe(values))


def _cycle_values(db, c, extra):
    from .ivf_cycles import get_cycle
    c = get_cycle(c["id"])
    donors = ", ".join(x for x in (c["egg_donor_code"] and f"eggs from donor {c['egg_donor_code']}",
                                   c["sperm_donor_code"] and f"sperm from donor {c['sperm_donor_code']}") if x)
    return {"female": c["female_name"], "female_mrn": c["female_mrn"], "male": c["male_name"], "male_mrn": c["male_mrn"],
            "couple_no": c["couple_no"], "cycle_no": c["cycle_no"], "cycle_type": c["cycle_type"], "doctor": c["doctor_name"],
            "donors": donors or "none", "sperm": f"donor sperm ({c['sperm_donor_code']})" if c["sperm_donor_code"]
            else "the partner's sperm", "date": date.today().strftime("%d %b %Y"), **extra}


def _extra(kind, f):
    if kind not in EXTRA:
        return {}
    key, label, lo, hi = EXTRA[kind]
    v = f.get(key, type=int)
    if v is None or not lo <= v <= hi:
        raise RuleError(f"{label}: enter a whole number from {lo} to {hi}.")
    return {key: v}


def _prepare(db, kind, scope, values, extra):
    t = template(db, kind)
    if t is None or not t["active"]:
        raise RuleError("This consent form is not in use (IVF Management → Consent Forms).")
    col, val = scope
    if db.execute(f"""SELECT 1 FROM ivf_consents WHERE kind = ? AND {col} = ? AND (status = 'Pending' OR
                          (status = 'Signed' AND (valid_until IS NULL OR valid_until >= date('now', 'localtime'))))""",
                  (kind, val)).fetchone():
        raise RuleError(f"{t['title']} is already prepared or signed: withdraw it before preparing a new one.")
    cols = {"kind": kind, col: val, "title": t["title"], "version": t["version"],
            "body": render_body(t["body"], {**values, **{k: v for k, v in extra.items()}}),
            "body_ar": render_body(t["body_ar"], {**values, **extra}) if t["body_ar"] else None,
            "created_by": g.user["id"], **extra}
    if col == "cycle_id":
        cols["couple_id"] = values["_couple_id"]
    xid = db.execute(f"INSERT INTO ivf_consents ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                     list(cols.values())).lastrowid
    audit("prepare", "ivf_consent", xid)
    return xid


def _back(x):
    return (url_for("ivfcycle.view", cid=x["cycle_id"]) if x["cycle_id"] else url_for("ivfdonor.view", did=x["donor_id"])) \
        + "#consents"


def _scope_require(x, action):
    """Cycle consents belong to Treatment Cycles, donor consents to Donors."""
    if x["cycle_id"]:
        require("ivf_cycles", action)
    else:
        require("ivf_donors", "view" if action in ("view", "print") else "edit")


def get_consent(xid):
    x = get_db().execute("SELECT * FROM ivf_consents WHERE id = ?", (xid,)).fetchone()
    if x is None:
        abort(404)
    return x


# ---------------------------------------------------------------- records

@bp.route("/cycle/<int:cid>/<kind>", methods=("POST",))
@requires("ivf_cycles", "edit")
def prepare_cycle(cid, kind):
    from .ivf_cycles import get_cycle
    db = get_db()
    c = get_cycle(cid)
    if kind not in cycle_kinds(c):
        abort(404)
    if c["status"] in ("Completed", "Cancelled"):
        raise RuleError(f"{c['cycle_no']} is {c['status'].lower()}: no new consents.")
    extra = _extra(kind, request.form)
    xid = _prepare(db, kind, ("cycle_id", cid), {**_cycle_values(db, c, extra), "_couple_id": c["couple_id"]}, extra)
    db.commit()
    flash("Consent prepared: print it, have it signed, then record the signature.", "success")
    return redirect(url_for("ivfcycle.view", cid=cid, consent=xid) + "#consents")


@bp.route("/donor/<int:did>", methods=("POST",))
@requires("ivf_donors", "edit")
def prepare_donor(did):
    from .ivf_donors import get_donor
    db = get_db()
    d = get_donor(did)
    values = {"donor_code": d["donor_code"], "gamete": "eggs (oocytes)" if d["donor_type"] == "Oocyte" else "sperm",
              "date": date.today().strftime("%d %b %Y")}
    _prepare(db, "donor", ("donor_id", did), values, {})
    db.commit()
    flash("Donor consent prepared: print it, have it signed, then record the signature.", "success")
    return redirect(url_for("ivfdonor.view", did=did) + "#consents")


@bp.route("/<int:xid>/sign", methods=("POST",))
def sign(xid):
    db = get_db()
    x = get_consent(xid)
    _scope_require(x, "edit")
    back = _back(x)
    if x["status"] != "Pending":
        raise RuleError(f"This consent is {x['status'].lower()}.", back=back)
    f = request.form
    try:
        on = date.fromisoformat(f.get("signed_on", ""))
    except ValueError:
        raise RuleError("Enter the date it was signed.", back=back)
    if on > date.today() or on.isoformat() < x["created_at"][:10]:
        raise RuleError("The signing date must be between the day it was prepared and today.", back=back)
    missing = [SIGNERS[s] for s in KINDS[x["kind"]][1] if not f.get(f"signed_{s}")]
    if missing:
        raise RuleError("Every person who must sign has to have signed: " + ", ".join(missing) + ".", back=back)
    witness = f.get("witness", "").strip()[:100]
    if not witness:
        raise RuleError("Enter the witness's name.", back=back)
    doc = db.execute("SELECT id FROM doctors WHERE id = ? AND active = 1", (f.get("doctor_id", type=int),)).fetchone()
    if doc is None:
        raise RuleError("Choose the doctor who counselled and countersigned.", back=back)
    upload, stored, original = request.files.get("file"), None, None
    if upload and upload.filename:
        from .uploads import check
        ext, why = check(upload, FILE_EXT)
        if why:
            raise RuleError("The scan must be a PDF or an image (JPG, PNG, WEBP).", back=back)
        stored = f"consent-{xid}-{secrets.token_hex(6)}.{ext}"
        upload.save(os.path.join(current_app.config["UPLOAD_DIR"], stored))
        original = os.path.basename(upload.filename)[:120]
    db.execute("""UPDATE ivf_consents SET status = 'Signed', signed_on = ?, valid_until = ?, signed_female = ?,
                  signed_male = ?, signed_donor = ?, witness = ?, doctor_id = ?, file = ?, original_name = ?, recorded_by = ?,
                  recorded_at = datetime('now', 'localtime') WHERE id = ?""",
               (on.isoformat(), valid_until(db, x, on), 1 if f.get("signed_female") else 0, 1 if f.get("signed_male") else 0,
                1 if f.get("signed_donor") else 0, witness, doc["id"], stored, original, g.user["id"], xid))
    audit("sign", "ivf_consent", xid)
    db.commit()
    flash(f"{x['title']} recorded as signed.", "success")
    return redirect(back)


@bp.route("/<int:xid>/withdraw", methods=("POST",))
def withdraw(xid):
    db = get_db()
    x = get_consent(xid)
    _scope_require(x, "edit")
    back = _back(x)
    reason = request.form.get("reason", "").strip()[:300]
    if x["status"] == "Withdrawn":
        raise RuleError("This consent is already withdrawn.", back=back)
    if not reason:
        raise RuleError("Give the reason (e.g. the couple withdrew consent, prepared in error).", back=back)
    db.execute("""UPDATE ivf_consents SET status = 'Withdrawn', withdrawn_at = datetime('now', 'localtime'),
                  withdrawn_by = ?, withdraw_reason = ? WHERE id = ?""", (g.user["id"], reason, xid))
    audit("withdraw", "ivf_consent", xid)
    db.commit()
    flash(f"{x['title']} withdrawn. Steps that need it are refused until a new consent is signed.", "success")
    return redirect(back)


@bp.route("/<int:xid>/print")
def print_consent(xid):
    db = get_db()
    x = get_consent(xid)
    _scope_require(x, "print")
    doctor = db.execute("SELECT full_name FROM doctors WHERE id = ?", (x["doctor_id"],)).fetchone() if x["doctor_id"] else None
    audit("print", "ivf_consent", xid)
    db.commit()
    return render_template("ivf/consent_print.html", x=x, signers=[SIGNERS[s] for s in KINDS[x["kind"]][1]],
                           doctor=doctor)


@bp.route("/<int:xid>/file")
def scan(xid):
    x = get_consent(xid)
    _scope_require(x, "view")
    if not x["file"]:
        abort(404)
    from .uploads import send
    return send(x["file"], FILE_EXT, download_name=x["original_name"] or x["file"])


# ---------------------------------------------------------------- templates

@master.route("/", methods=("GET", "POST"))
@master.route("/<kind>", methods=("GET", "POST"))
@requires("ivf_consent_forms", "view")
def forms(kind=None):
    db = get_db()
    if kind and kind not in KINDS:
        abort(404)
    if request.method == "POST":
        require("ivf_consent_forms", "edit")
        t = common_template(db, kind)
        f = request.form
        title, body = f.get("title", "").strip()[:150], f.get("body", "").strip()[:8000]
        body_ar = f.get("body_ar", "").strip()[:8000] or None
        if not title or not body:
            flash("Enter the title and the text.", "error")
            return redirect(url_for("ivfconsentforms.forms", kind=kind))
        version = t["version"] + (1 if (title, body, body_ar) != (t["title"], t["body"], t["body_ar"]) else 0)
        days = f.get("valid_days", type=int) if (f.get("valid_days") or "").strip() else None
        if days is not None and not 1 <= days <= 3650:
            flash("Valid for: 1 to 3650 days, or empty for no end.", "error")
            return redirect(url_for("ivfconsentforms.forms", kind=kind))
        db.execute("""UPDATE ivf_consent_templates SET title = ?, body = ?, body_ar = ?, version = ?, required = ?, active = ?,
                      valid_days = ?, updated_at = datetime('now', 'localtime'), updated_by = ? WHERE kind = ?""",
                   (title, body, body_ar, version, 1 if f.get("required") else 0, 1 if f.get("active") else 0, days,
                    g.user["id"], kind))
        audit("update", "ivf_consent_template", t["id"])
        db.commit()
        flash(f"Consent form saved (version {version}). Consents already prepared keep their own text.", "success")
        return redirect(url_for("ivfconsentforms.forms"))
    rows = db.execute("SELECT * FROM ivf_consent_templates ORDER BY id").fetchall()
    return render_template("ivf/consent_forms.html", rows=rows, current=common_template(db, kind) if kind else None, kind=kind,
                           kinds=KINDS, signers=SIGNERS)
