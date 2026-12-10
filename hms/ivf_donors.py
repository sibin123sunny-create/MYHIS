"""IVF Management → Donors: egg (oocyte) and sperm donors for couples who need donor gametes.

Donors are anonymous to recipients: a recipient cycle, its print and the cryo list show only the donor code
(DNR2026000001) and non-identifying characteristics (blood group, height, build, colouring, ethnicity, education).
Name, phone and ID are kept here and shown only to holders of the Donors menu.

Screening: each test of the `ivf_donor_test` dropdown list (HIV, HBsAg, HCV, VDRL, …) is recorded with its date and
whether it is normal. A donor becomes Eligible only when every listed test has a normal result taken within
SCREENING_DAYS; the screening is then valid until the oldest of those tests + SCREENING_DAYS. Any abnormal result makes
the donor Not eligible. A donor can be used by at most `use_limit` cycles (cancelled cycles don't count).

Sperm donors' frozen samples are vials (`ivf_donor_samples`: label, tank, canister, position). A cycle with donor
sperm uses one vial at the egg retrieval (IVF / ICSI) or the insemination (IUI): the vial becomes Used."""
from datetime import date, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import require, requires

bp = Blueprint("ivfdonor", __name__, url_prefix="/ivf/donors")

DONOR_TYPES = ["Oocyte", "Sperm"]
STATUSES = ["Screening", "Eligible", "Not eligible", "Retired"]
SCREENING_DAYS = 180
QUARANTINE_DAYS = 180  # donor sperm is released only after a retest this long after collection
TRAITS = ("blood_group", "height_cm", "weight_kg", "complexion", "eye_colour", "hair_colour", "ethnicity", "education")


def next_donor_no(db):
    prefix = f"DNR{date.today().year}"
    row = db.execute("SELECT donor_code FROM ivf_donors WHERE donor_code LIKE ? ORDER BY donor_code DESC LIMIT 1",
                     (prefix + "%",)).fetchone()
    return f"{prefix}{(int(row['donor_code'][len(prefix):]) + 1 if row else 1):06d}"


def get_donor(did):
    d = get_db().execute("SELECT * FROM ivf_donors WHERE id = ?", (did,)).fetchone()
    if d is None:
        abort(404)
    return d


def uses(db, did):
    return db.execute("""SELECT COUNT(*) FROM ivf_cycles WHERE (egg_donor_id = ? OR sperm_donor_id = ?)
                         AND status != 'Cancelled'""", (did, did)).fetchone()[0]


def latest_tests(db, did):
    """{test: latest row} of the donor's screening tests."""
    out = {}
    for r in db.execute("SELECT * FROM ivf_donor_tests WHERE donor_id = ? ORDER BY tested_on, id", (did,)):
        out[r["test"]] = r
    return out


def screening_check(db, d):
    """(problems, valid_until): what stops the donor being eligible today, and until when the screening holds."""
    from .fields import lookups
    required = lookups()["ivf_donor_test"]
    latest = latest_tests(db, d["id"])
    cutoff = (date.today() - timedelta(days=SCREENING_DAYS)).isoformat()
    problems, dates = [], []
    for t in required:
        r = latest.get(t)
        if r is None:
            problems.append(f"{t}: not recorded")
        elif r["abnormal"]:
            problems.append(f"{t}: abnormal ({r['result'] or 'positive'})")
        elif r["tested_on"] < cutoff:
            problems.append(f"{t}: older than {SCREENING_DAYS} days")
        else:
            dates.append(r["tested_on"])
    valid = (date.fromisoformat(min(dates)) + timedelta(days=SCREENING_DAYS)).isoformat() if dates and not problems else None
    return problems, valid


def usable_problem(db, d, donor_type):
    """Why the donor can't be used for a cycle today (None when they can)."""
    if d is None:
        return "Choose the donor."
    if d["donor_type"] != donor_type:
        return f"{d['donor_code']} is a {d['donor_type'].lower()} donor."
    if d["status"] != "Eligible":
        return f"{d['donor_code']} is {d['status'].lower()}: only eligible donors can be used."
    if not d["screening_valid_until"] or d["screening_valid_until"] < date.today().isoformat():
        return f"{d['donor_code']}'s screening has expired: record new tests and mark the donor eligible again."
    if uses(db, d["id"]) >= d["use_limit"]:
        return f"{d['donor_code']} has reached the use limit ({d['use_limit']} cycle(s))."
    if donor_type == "Sperm" and not db.execute(
            """SELECT 1 FROM ivf_donor_samples WHERE donor_id = ? AND status = 'Frozen'
               AND released_at IS NOT NULL""", (d["id"],)).fetchone():
        return f"{d['donor_code']} has no released sperm vials (none frozen, or still in quarantine until retested)."
    return None


def eligible(db, donor_type):
    """Donors that can be used for a cycle today (for the cycle forms)."""
    rows = db.execute("SELECT * FROM ivf_donors WHERE donor_type = ? AND status = 'Eligible' ORDER BY donor_code",
                      (donor_type,)).fetchall()
    return [r for r in rows if usable_problem(db, r, donor_type) is None]


def traits(d):
    """Non-identifying summary shown to the clinic on a recipient cycle."""
    if d is None:
        return ""
    parts = [d["blood_group"], f"{d['height_cm']:g} cm" if d["height_cm"] else None,
             f"{d['weight_kg']:g} kg" if d["weight_kg"] else None, d["complexion"], d["eye_colour"] and f"{d['eye_colour']} eyes",
             d["hair_colour"] and f"{d['hair_colour']} hair", d["ethnicity"], d["education"],
             f"{(date.today() - date.fromisoformat(d['date_of_birth'])).days // 365} yrs" if d["date_of_birth"] else None]
    return " · ".join(p for p in parts if p)


def frozen_samples(db, did):
    """Vials that can be thawed: frozen and released from quarantine."""
    return db.execute("""SELECT * FROM ivf_donor_samples WHERE donor_id = ? AND status = 'Frozen' AND released_at IS NOT NULL
                         ORDER BY collected_on, id""", (did,)).fetchall()


def use_sample(db, c, sample_id):
    """Thaw one of the cycle's sperm donor's vials for this cycle (retrieval or IUI)."""
    s = db.execute("SELECT * FROM ivf_donor_samples WHERE id = ? AND donor_id = ? AND status = 'Frozen'",
                   (sample_id, c["sperm_donor_id"])).fetchone() if sample_id else None
    if s is None:
        raise RuleError("Choose the donor sperm vial thawed for this cycle.")
    if not s["released_at"]:
        raise RuleError(f"Vial {s['label']} is in quarantine until the donor is retested (after {s['quarantine_until']}).")
    db.execute("""UPDATE ivf_donor_samples SET status = 'Used', used_cycle_id = ?, used_at = datetime('now', 'localtime'),
                  updated_by = ? WHERE id = ?""", (c["id"], g.user["id"], s["id"]))
    audit("use", "ivf_donor_sample", s["id"])
    return s["id"]


# ---------------------------------------------------------------- pages

@bp.route("/")
@requires("ivf_donors", "view")
def index():
    db = get_db()
    f = {k: request.args.get(k, "") for k in ("type", "status", "blood_group", "q")}
    where, params = [], []
    if f["type"] in DONOR_TYPES:
        where.append("d.donor_type = ?")
        params.append(f["type"])
    if f["status"] in STATUSES:
        where.append("d.status = ?")
        params.append(f["status"])
    if f["blood_group"]:
        where.append("d.blood_group = ?")
        params.append(f["blood_group"])
    if f["q"]:
        where.append("(d.donor_code LIKE ? OR d.full_name LIKE ? OR d.phone LIKE ?)")
        params += [f"%{f['q']}%"] * 3
    rows = db.execute(f"""SELECT d.*, (SELECT COUNT(*) FROM ivf_cycles c WHERE (c.egg_donor_id = d.id OR c.sperm_donor_id = d.id)
                                       AND c.status != 'Cancelled') AS used,
                                (SELECT COUNT(*) FROM ivf_donor_samples s WHERE s.donor_id = d.id AND s.status = 'Frozen') AS vials
                          FROM ivf_donors d {'WHERE ' + ' AND '.join(where) if where else ''}
                          ORDER BY d.status = 'Eligible' DESC, d.donor_code DESC LIMIT 300""", params).fetchall()
    from .fields import lookups
    return render_template("ivf/donors.html", rows=rows, f=f, types=DONOR_TYPES, statuses=STATUSES,
                           blood_groups=lookups()["blood_group"], today=date.today().isoformat())


def read_donor(f):
    from .fields import lookups
    data = {"donor_type": f.get("donor_type", ""), "full_name": f.get("full_name", "").strip()[:100],
            "phone": f.get("phone", "").strip()[:30] or None, "id_number": f.get("id_number", "").strip()[:40] or None,
            "date_of_birth": f.get("date_of_birth") or None, "blood_group": f.get("blood_group") or None,
            "complexion": f.get("complexion", "").strip()[:30] or None, "eye_colour": f.get("eye_colour", "").strip()[:30] or None,
            "hair_colour": f.get("hair_colour", "").strip()[:30] or None, "ethnicity": f.get("ethnicity", "").strip()[:40] or None,
            "education": f.get("education", "").strip()[:60] or None, "occupation": f.get("occupation", "").strip()[:60] or None,
            "notes": f.get("notes", "").strip()[:500] or None}
    errors = []
    if data["donor_type"] not in DONOR_TYPES:
        errors.append("Choose whether this is an egg (oocyte) or sperm donor.")
    if not data["full_name"]:
        errors.append("Enter the donor's name (kept confidential).")
    if not data["date_of_birth"]:
        errors.append("Enter the date of birth.")
    else:
        try:
            age = (date.today() - date.fromisoformat(data["date_of_birth"])).days // 365
            if not 18 <= age <= 55:
                errors.append("The donor must be between 18 and 55 years old.")
        except ValueError:
            errors.append("Enter a valid date of birth.")
    if data["blood_group"] and data["blood_group"] not in lookups()["blood_group"]:
        errors.append("Choose a valid blood group.")
    for k, lo, hi, label in (("height_cm", 100, 230, "Height"), ("weight_kg", 30, 200, "Weight")):
        raw = (f.get(k) or "").strip()
        v = finite_float(raw) if raw else None
        if raw and (v is None or not lo <= v <= hi):
            errors.append(f"{label}: enter a number from {lo} to {hi}.")
        data[k] = round(v, 1) if v is not None else None
    limit = f.get("use_limit", type=int)
    if not limit or not 1 <= limit <= 50:
        errors.append("Use limit: the number of cycles that may use this donor (1 to 50).")
    data["use_limit"] = limit
    return data, errors


@bp.route("/new", methods=("GET", "POST"))
@requires("ivf_donors", "create")
def create():
    from .fields import lookups
    db = get_db()
    form = request.form.to_dict() if request.method == "POST" else {"donor_type": request.args.get("type", "Oocyte")}
    if request.method == "POST":
        data, errors = read_donor(request.form)
        if errors:
            for e in errors:
                flash(e, "error")
        else:
            data.update(donor_code=next_donor_no(db), created_by=g.user["id"])
            did = db.execute(f"INSERT INTO ivf_donors ({', '.join(data)}) VALUES ({', '.join('?' * len(data))})",
                             list(data.values())).lastrowid
            audit("create", "ivf_donor", did)
            db.commit()
            flash(f"Donor {data['donor_code']} registered. Record the screening tests, then mark the donor eligible.", "success")
            return redirect(url_for("ivfdonor.view", did=did))
    return render_template("ivf/donor_form.html", form=form, d=None, types=DONOR_TYPES,
                           blood_groups=lookups()["blood_group"])


@bp.route("/<int:did>", methods=("GET", "POST"))
@requires("ivf_donors", "view")
def view(did):
    from .fields import lookups
    db = get_db()
    d = get_donor(did)
    if request.method == "POST":
        require("ivf_donors", "edit")
        data, errors = read_donor(request.form)
        if data["donor_type"] != d["donor_type"] and uses(db, did):
            errors.append("This donor has been used in a cycle: the donor type cannot change.")
        if errors:
            for e in errors:
                flash(e, "error")
            return render_template("ivf/donor_form.html", form=request.form.to_dict(), d=d, types=DONOR_TYPES,
                                   blood_groups=lookups()["blood_group"])
        db.execute(f"UPDATE ivf_donors SET {', '.join(k + ' = ?' for k in data)}, updated_at = datetime('now', 'localtime'), "
                   "updated_by = ? WHERE id = ?", [*data.values(), g.user["id"], did])
        audit("update", "ivf_donor", did)
        db.commit()
        flash("Donor saved.", "success")
        return redirect(url_for("ivfdonor.view", did=did))
    if request.args.get("edit") and can_edit():
        return render_template("ivf/donor_form.html", form=dict(d), d=d, types=DONOR_TYPES,
                               blood_groups=lookups()["blood_group"])
    problems, valid = screening_check(db, d)
    tests = db.execute("""SELECT t.*, u.full_name AS by_name FROM ivf_donor_tests t LEFT JOIN users u ON u.id = t.recorded_by
                          WHERE t.donor_id = ? ORDER BY t.tested_on DESC, t.id DESC""", (did,)).fetchall()
    samples = db.execute("""SELECT s.*, c.cycle_no FROM ivf_donor_samples s LEFT JOIN ivf_cycles c ON c.id = s.used_cycle_id
                            WHERE s.donor_id = ? ORDER BY s.status = 'Frozen' DESC, s.id""", (did,)).fetchall()
    cycles = db.execute("""SELECT c.id, c.cycle_no, c.cycle_type, c.status, c.created_at, cp.couple_no FROM ivf_cycles c
                           JOIN ivf_couples cp ON cp.id = c.couple_id
                           WHERE c.egg_donor_id = ? OR c.sperm_donor_id = ? ORDER BY c.id DESC""", (did, did)).fetchall()
    from .ivf_consents import consent_panel, SIGNERS
    return render_template("ivf/donor.html", d=d, tests=tests, consent_rows=consent_panel(db, ["donor"], donor_id=did),
                           signer_names=SIGNERS, doctors=db.execute(
                               "SELECT id, full_name FROM doctors WHERE active = 1 ORDER BY full_name").fetchall(), samples=samples, cycles=cycles, problems=problems,
                           valid=valid, used=uses(db, did), test_names=lookups()["ivf_donor_test"], statuses=STATUSES,
                           traits=traits(d), today=date.today().isoformat(), screening_days=SCREENING_DAYS,
                           quarantine_days=QUARANTINE_DAYS)


def can_edit():
    from .modules import can
    return can("ivf_donors", "edit")


@bp.route("/<int:did>/test", methods=("POST",))
@requires("ivf_donors", "edit")
def add_test(did):
    from .fields import lookups
    db = get_db()
    d = get_donor(did)
    f = request.form
    test = f.get("test", "")
    if test not in lookups()["ivf_donor_test"]:
        raise RuleError("Choose the screening test.")
    try:
        on = date.fromisoformat(f.get("tested_on", ""))
    except ValueError:
        raise RuleError("Enter the test date.")
    if on > date.today():
        raise RuleError("The test date cannot be in the future.")
    abnormal = f.get("outcome") == "abnormal"
    if f.get("outcome") not in ("normal", "abnormal"):
        raise RuleError("Choose whether the result is normal (negative) or abnormal (positive).")
    tid = db.execute("""INSERT INTO ivf_donor_tests (donor_id, test, tested_on, abnormal, result, recorded_by)
                        VALUES (?, ?, ?, ?, ?, ?)""",
                     (did, test, on.isoformat(), 1 if abnormal else 0, f.get("result", "").strip()[:100] or None,
                      g.user["id"])).lastrowid
    audit("create", "ivf_donor_test", tid)
    msg = f"{test} recorded."
    if abnormal and d["status"] in ("Screening", "Eligible"):
        db.execute("UPDATE ivf_donors SET status = 'Not eligible', screening_valid_until = NULL WHERE id = ?", (did,))
        audit("status:Not eligible", "ivf_donor", did)
        msg += " The result is abnormal: the donor is now not eligible."
    db.commit()
    flash(msg, "success")
    return redirect(url_for("ivfdonor.view", did=did) + "#screening")


@bp.route("/<int:did>/status", methods=("POST",))
@requires("ivf_donors", "edit")
def set_status(did):
    db = get_db()
    d = get_donor(did)
    status = request.form.get("status", "")
    if status not in STATUSES or status == d["status"]:
        raise RuleError("Choose the new status.")
    reason = request.form.get("reason", "").strip()[:200]
    valid = None
    if status == "Eligible":
        problems, valid = screening_check(db, d)
        if problems:
            raise RuleError("The screening is not complete: " + "; ".join(problems) + ".")
        from .ivf_consents import require_signed
        require_signed(db, ["donor"], donor_id=did, back=url_for("ivfdonor.view", did=did) + "#consents")
    elif status in ("Not eligible", "Retired") and not reason:
        raise RuleError("Give the reason.")
    db.execute("""UPDATE ivf_donors SET status = ?, screening_valid_until = ?, status_reason = ?,
                  updated_at = datetime('now', 'localtime'), updated_by = ? WHERE id = ?""",
               (status, valid, reason or None, g.user["id"], did))
    audit(f"status:{status}", "ivf_donor", did)
    db.commit()
    flash(f"{d['donor_code']} is now {status.lower()}" + (f" (screening valid until {valid})." if valid else "."), "success")
    return redirect(url_for("ivfdonor.view", did=did))


@bp.route("/<int:did>/samples", methods=("POST",))
@requires("ivf_donors", "edit")
def add_samples(did):
    db = get_db()
    d = get_donor(did)
    if d["donor_type"] != "Sperm":
        raise RuleError("Frozen vials are kept for sperm donors.")
    f = request.form
    n = f.get("count", type=int)
    if not n or not 1 <= n <= 30:
        raise RuleError("Enter the number of vials (1 to 30).")
    try:
        on = date.fromisoformat(f.get("collected_on", ""))
    except ValueError:
        raise RuleError("Enter the collection date.")
    if on > date.today():
        raise RuleError("The collection date cannot be in the future.")
    place = {k: f.get(k, "").strip()[:40] for k in ("tank", "canister", "position")}
    if not all(place.values()):
        raise RuleError("Enter the tank, canister and position of the vials.")
    start = db.execute("SELECT COUNT(*) FROM ivf_donor_samples WHERE donor_id = ?", (did,)).fetchone()[0]
    for i in range(1, n + 1):
        db.execute("""INSERT INTO ivf_donor_samples (donor_id, label, collected_on, quarantine_until, tank, canister,
                                                     position, motility, count_m, created_by)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                   (did, f"{d['donor_code']}-V{start + i}", on.isoformat(),
                    (on + timedelta(days=QUARANTINE_DAYS)).isoformat(), place["tank"], place["canister"],
                    place["position"], finite_float(f.get("motility") or "") if f.get("motility") else None,
                    finite_float(f.get("count_m") or "") if f.get("count_m") else None, g.user["id"]))
    audit("samples", "ivf_donor", did)
    db.commit()
    flash(f"{n} vial(s) stored, in quarantine until {(on + timedelta(days=QUARANTINE_DAYS)).strftime('%d %b %Y')}: "
          "release them after the donor is retested.", "success")
    return redirect(url_for("ivfdonor.view", did=did) + "#samples")


@bp.route("/sample/<int:sid>/discard", methods=("POST",))
@requires("ivf_donors", "edit")
def discard_sample(sid):
    db = get_db()
    s = db.execute("SELECT * FROM ivf_donor_samples WHERE id = ?", (sid,)).fetchone()
    if s is None:
        abort(404)
    reason = request.form.get("reason", "").strip()[:200]
    if s["status"] != "Frozen":
        raise RuleError("Only frozen vials can be discarded.")
    if not reason:
        raise RuleError("Give the reason for discarding the vial.")
    db.execute("""UPDATE ivf_donor_samples SET status = 'Discarded', discard_reason = ?, updated_by = ?
                  WHERE id = ?""", (reason, g.user["id"], sid))
    audit("discard", "ivf_donor_sample", sid)
    db.commit()
    flash(f"Vial {s['label']} discarded.", "success")
    return redirect(url_for("ivfdonor.view", did=s["donor_id"]) + "#samples")


def release_problems(db, d, vial):
    """Why a quarantined vial can't be released yet (empty when it can): the quarantine is over and every screening
    test was repeated, normal, on or after the end of the quarantine."""
    from .fields import lookups
    if vial["quarantine_until"] and vial["quarantine_until"] > date.today().isoformat():
        return [f"quarantine until {vial['quarantine_until']}"]
    latest = latest_tests(db, d["id"])
    out = []
    for t in lookups()["ivf_donor_test"]:
        r = latest.get(t)
        if r is None or r["tested_on"] < (vial["quarantine_until"] or ""):
            out.append(f"{t}: retest after {vial['quarantine_until']}")
        elif r["abnormal"]:
            out.append(f"{t}: abnormal")
    return out


@bp.route("/<int:did>/release", methods=("POST",))
@requires("ivf_donors", "edit")
def release(did):
    """Release the donor's quarantined vials whose quarantine is over and whose retests are all normal."""
    db = get_db()
    d = get_donor(did)
    vials = db.execute("""SELECT * FROM ivf_donor_samples WHERE donor_id = ? AND status = 'Frozen' AND released_at IS NULL
                          ORDER BY collected_on, id""", (did,)).fetchall()
    if not vials:
        raise RuleError("No vials are waiting in quarantine.")
    done, why = [], {}
    for v in vials:
        p = release_problems(db, d, v)
        if p:
            why[v["label"]] = p
        else:
            db.execute("""UPDATE ivf_donor_samples SET released_at = datetime('now', 'localtime'), released_by = ?,
                          release_note = 'Retest normal after quarantine' WHERE id = ?""", (g.user["id"], v["id"]))
            audit("release", "ivf_donor_sample", v["id"])
            done.append(v["label"])
    if not done:
        first = next(iter(why.values()))
        raise RuleError("No vial can be released yet: " + "; ".join(first) + ".")
    db.commit()
    flash(f"Released {len(done)} vial(s): {', '.join(done)}." + (f" Still in quarantine: {len(why)}." if why else ""),
          "success")
    return redirect(url_for("ivfdonor.view", did=did) + "#samples")
