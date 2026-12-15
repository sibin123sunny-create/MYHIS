"""Service Management → Laboratory → Cross-match (phase 58c-1): patients' blood bank samples and cross-matches when
Blood Bank Setup → Settings → *Results entered in* is **Laboratory**.

    To result: the received sample's ABO / Rh and antibody screen, and the cross-match of each unit the blood bank
    reserved (Entered) → To authorise: a different lab user authorises or returns them.

A sample group that differs from the patient's earlier authorised group is refused at entry and at authorisation.
An authorised incompatible cross-match frees the unit. Only authorised results count in the Blood Bank.

Blueprint `bbxlab` (/service/lab/crossmatch, menu `lab_crossmatch` view / edit / authorise).
"""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..errors import RuleError
from ..modules import require, requires
from . import ABO_GROUPS, ANTIBODY_SCREENS, RH_TYPES, XM_METHODS, XM_RESULTS, din_display, now_str, result_source
from .requests import REQ_SQL, check_xm_values, finish_xm, get_request, history_conflict, save_sample_result

bp = Blueprint("bbxlab", __name__, url_prefix="/service/lab/crossmatch")

TABS = {"result": "To result", "authorise": "To authorise", "done": "Done"}


def lab_items(db, rid):
    samples = db.execute("""SELECT s.*, eu.full_name AS entered_name FROM bb_patient_samples s
                            LEFT JOIN users eu ON eu.id = s.entered_by WHERE s.request_id = ? ORDER BY s.id""",
                         (rid,)).fetchall()
    xms = db.execute("""SELECT x.*, u.din, u.product_code, u.product_name, u.abo_group AS unit_abo, u.rh_d AS unit_rh,
                               s.antibody_screen, s.sample_no, eu.full_name AS entered_name
                        FROM bb_crossmatches x JOIN bb_units u ON u.id = x.unit_id
                        JOIN bb_patient_samples s ON s.id = x.sample_id LEFT JOIN users eu ON eu.id = x.entered_by
                        WHERE x.request_id = ? AND x.status != 'Cancelled' ORDER BY x.id""", (rid,)).fetchall()
    return samples, xms


def stage(samples, xms):
    if any(s["status"] == "Entered" for s in samples) or any(x["status"] == "Entered" for x in xms):
        return "authorise"
    if any(s["status"] in ("Received", "Returned") for s in samples) or any(x["status"] == "Pending" for x in xms):
        return "result"
    return "done" if samples else None


@bp.route("/")
@requires("lab_crossmatch", "view")
def index():
    db = get_db()
    if result_source(db) != "Laboratory":
        flash("Patient blood bank tests are entered in the Blood Bank (Blood Bank Setup → Settings).", "info")
    tab = request.args.get("tab") if request.args.get("tab") in TABS else "result"
    rows, counts = [], {"result": 0, "authorise": 0}
    for r in db.execute(f"{REQ_SQL} WHERE r.status != 'Cancelled' ORDER BY r.id DESC LIMIT 300").fetchall():
        samples, xms = lab_items(db, r["id"])
        st = stage(samples, xms)
        if st in counts:
            counts[st] += 1
        if st == tab:
            rows.append(dict(r, n_samples=len(samples), n_xm=len(xms)))
    return render_template("blood_bank/xlab_list.html", rows=rows, tab=tab, tabs=TABS, counts=counts)


@bp.route("/<int:rid>", methods=("GET", "POST"))
@requires("lab_crossmatch", "view")
def entry(rid):
    db = get_db()
    r = get_request(db, rid)
    back = url_for("bbxlab.entry", rid=rid)
    samples, xms = lab_items(db, rid)
    if request.method == "POST":
        require("lab_crossmatch", "edit")
        if result_source(db) != "Laboratory":
            raise RuleError("Patient blood bank tests are entered in the Blood Bank (Blood Bank Setup → Settings).",
                            back=back)
        n = 0
        for s in samples:
            if s["status"] in ("Received", "Returned") and request.form.get(f"abo_{s['id']}"):
                f = {"abo_group": request.form.get(f"abo_{s['id']}"), "rh_d": request.form.get(f"rh_{s['id']}"),
                     "antibody_screen": request.form.get(f"screen_{s['id']}")}
                save_sample_result(db, s, f, False, back)
                n += 1
        for x in xms:
            method, result = request.form.get(f"method_{x['id']}") or "", request.form.get(f"result_{x['id']}") or ""
            if x["status"] != "Pending" or not (method or result):
                continue
            check_xm_values(x, method, result, back)
            db.execute("""UPDATE bb_crossmatches SET method = ?, result = ?, status = 'Entered', entered_by = ?,
                          entered_at = ? WHERE id = ?""", (method, result, g.user["id"], now_str(), x["id"]))
            n += 1
        if not n:
            raise RuleError("Choose at least one result.", back=back)
        audit("lab_crossmatch_entry", "bb_request", rid, f"{n} results")
        db.commit()
        flash(f"{n} results entered. A second lab user must authorise them.", "success")
        return redirect(back)
    return render_template("blood_bank/xlab_entry.html", r=r, samples=samples, xms=xms, abo_groups=ABO_GROUPS,
                           rh_types=RH_TYPES, screens=ANTIBODY_SCREENS, methods=XM_METHODS, xm_results=XM_RESULTS,
                           din_display=din_display, source=result_source(db))


@bp.route("/<int:rid>/authorise", methods=("POST",))
@requires("lab_crossmatch", "authorise")
def authorise(rid):
    db = get_db()
    get_request(db, rid)
    back = url_for("bbxlab.entry", rid=rid)
    samples, xms = lab_items(db, rid)
    s_rows = [s for s in samples if s["status"] == "Entered"]
    x_rows = [x for x in xms if x["status"] == "Entered"]
    if not s_rows and not x_rows:
        raise RuleError("Nothing waits for authorisation.", back=back)
    me = g.user["id"]
    if any(o["entered_by"] == me for o in s_rows + x_rows):
        raise RuleError("A result must be authorised by someone other than the person who entered it.", back=back)
    now = now_str()
    if request.form.get("choice") == "return":
        note = " ".join((request.form.get("note") or "").split())[:200]
        if not note:
            raise RuleError("Give the reason for returning the results.", back=back)
        for s in s_rows:
            db.execute("""UPDATE bb_patient_samples SET status = 'Returned', abo_group = NULL, rh_d = NULL,
                          antibody_screen = NULL, note = ? WHERE id = ?""", (f"Returned: {note}", s["id"]))
        for x in x_rows:
            db.execute("""UPDATE bb_crossmatches SET status = 'Pending', method = NULL, result = NULL, note = ?
                          WHERE id = ?""", (f"Returned: {note}", x["id"]))
        audit("lab_crossmatch_return", "bb_request", rid, note)
        db.commit()
        flash("Results returned for correction.", "success")
        return redirect(back)
    for s in s_rows:
        conflict = history_conflict(db, s["patient_id"], s["abo_group"], s["rh_d"], s["id"])
        if conflict:
            raise RuleError(conflict, back=back)
        db.execute("UPDATE bb_patient_samples SET status = 'Authorised', authorised_by = ?, authorised_at = ? WHERE id = ?",
                   (me, now, s["id"]))
    for x in x_rows:
        db.execute("UPDATE bb_crossmatches SET status = 'Authorised', authorised_by = ?, authorised_at = ? WHERE id = ?",
                   (me, now, x["id"]))
        finish_xm(db, x, x["result"])
    audit("lab_crossmatch_authorise", "bb_request", rid, f"{len(s_rows)} samples, {len(x_rows)} cross-matches")
    db.commit()
    flash("Results authorised.", "success")
    return redirect(back)
