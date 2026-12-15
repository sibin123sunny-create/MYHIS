"""Service Management → Laboratory → Donor Tests (phase 58b-3): the laboratory's worklist for blood donations.

Blood donors are not patients, so their tests don't go through the patient lab engine (orders, bills, samples).
When Blood Bank Setup → Settings → *Results entered in* is **Laboratory** (the default), every collection's test
tubes come here under the donation number:

    To receive → (tube received) → To result: ABO / Rh and each infection test entered (Entered)
    → To authorise: a different lab user authorises (Authorised) or returns a result for correction (Returned).

Only authorised results count in the Blood Bank, which keeps the reactive decision (block the donor / repeat the
test – a repeat comes back here as a new attempt), the release and the manual release.

Blueprint `bblab` (/service/lab/donor-tests, menu `lab_donor_tests` view / edit / authorise).
"""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..errors import RuleError
from ..modules import requires
from . import ABO_GROUPS, RH_TYPES, TTI_RESULTS, din_display, donor_group_text, iso7064_check, now_str, result_source
from .collection import collection_row
from .processing import tti_state

bp = Blueprint("bblab", __name__, url_prefix="/service/lab/donor-tests")

TABS = {"receive": "To receive", "result": "To result", "authorise": "To authorise", "done": "Done"}


def lab_stage(db, c, state):
    """Where a collection's tubes are in the lab: receive / result / authorise / done (None = nothing for the lab)."""
    if c["outcome"] == "Failed" or state["blocked"]:
        return None
    if not c["lab_received_at"]:
        return "receive"
    if state["pending"] or c["grouping_status"] == "Entered":
        return "authorise"
    if state["to_enter"] or not c["abo_group"]:
        return "result"
    return "done"


def _rows(db, tab):
    out = []
    for c in db.execute("""SELECT c.*, d.donor_no FROM bb_collections c JOIN bb_donors d ON d.id = c.donor_id
                           WHERE c.outcome != 'Failed' ORDER BY c.started_at DESC LIMIT 400""").fetchall():
        state = tti_state(db, c["id"])
        stage = lab_stage(db, c, state)
        if stage == tab:
            out.append(dict(c, n_enter=len(state["to_enter"]), n_pending=len(state["pending"]),
                            n_tests=len(state["rows"])))
    return out


def _collection(db, cid):
    c = collection_row(db, cid)
    if c["outcome"] == "Failed":
        abort(404)
    return c


@bp.route("/", methods=("GET", "POST"))
@requires("lab_donor_tests", "view")
def index():
    db = get_db()
    if result_source(db) != "Laboratory":
        flash("Donor tests are entered in the Blood Bank (Blood Bank Setup → Settings).", "info")
    if request.method == "POST":
        from ..modules import require
        require("lab_donor_tests", "edit")
        ids = {int(x) for x in request.form.getlist("cid") if x.isdigit()}
        scanned = "".join((request.form.get("din") or "").split()).upper().lstrip("=")[:13]
        if scanned:
            r = db.execute("SELECT id FROM bb_collections WHERE din = ?", (scanned,)).fetchone()
            if r is None:
                raise RuleError(f"No donation with number {scanned}.", back=url_for("bblab.index"))
            ids.add(r["id"])
        n = 0
        for cid in ids:
            n += db.execute("""UPDATE bb_collections SET lab_received_at = ?, lab_received_by = ?
                               WHERE id = ? AND lab_received_at IS NULL AND outcome != 'Failed'""",
                            (now_str(), g.user["id"], cid)).rowcount
        if n:
            audit("lab_receive", "bb_collection", None, f"{n} donation tubes")
        db.commit()
        flash(f"{n} donation tubes received." if n else "Tick or scan the tubes received.", "success" if n else "error")
        return redirect(url_for("bblab.index", tab="receive"))
    tab = request.args.get("tab") if request.args.get("tab") in TABS else "receive"
    counts = {k: len(_rows(db, k)) for k in ("receive", "result", "authorise")}
    return render_template("blood_bank/lab_list.html", rows=_rows(db, tab), tab=tab, tabs=TABS, counts=counts,
                           din_display=din_display)


@bp.route("/<int:cid>", methods=("GET", "POST"))
@requires("lab_donor_tests", "view")
def entry(cid):
    db = get_db()
    c = _collection(db, cid)
    back = url_for("bblab.entry", cid=cid)
    state = tti_state(db, cid)
    released = db.execute("SELECT 1 FROM bb_units WHERE collection_id = ? AND status = 'Available' AND untested = 0",
                          (cid,)).fetchone() is not None
    if request.method == "POST":
        from ..modules import require
        require("lab_donor_tests", "edit")
        if result_source(db) != "Laboratory":
            raise RuleError("Donor tests are entered in the Blood Bank (Blood Bank Setup → Settings).", back=back)
        if not c["lab_received_at"]:
            raise RuleError("Receive the tube before entering results.", back=back)
        if state["blocked"] or released:
            raise RuleError("This donation's results are closed.", back=back)
        saved, reactive = 0, []
        abo, rh = request.form.get("abo_group") or "", request.form.get("rh_d") or ""
        if (abo or rh) and c["grouping_status"] != "Authorised":
            if abo not in ABO_GROUPS or rh not in RH_TYPES:
                raise RuleError("Choose the ABO group and the Rh D type.", back=back)
            db.execute("""UPDATE bb_collections SET abo_group = ?, rh_d = ?, grouping_status = 'Entered', grouped_at = ?,
                          grouped_by = ? WHERE id = ?""", (abo, rh, now_str(), g.user["id"], cid))
            saved += 1
        for i in state["to_enter"]:
            t = i["test"]
            res = request.form.get(f"result_{t['id']}") or ""
            if not res:
                continue
            if res not in TTI_RESULTS:
                raise RuleError("Choose Non-reactive, Reactive or Indeterminate.", back=back)
            if res != "Non-reactive" and request.form.get(f"confirm_{t['id']}") != "1":
                raise RuleError(f"Tick the confirmation for the {res.lower()} {t['name']} result.", back=back)
            db.execute("""INSERT INTO bb_donation_tests (donation_id, collection_id, test_id, test_code, test_name, result,
                                                         attempt, entered_by, status)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Entered')""",
                       (c["donation_id"], cid, t["id"], t["code"], t["name"], res, i["next_attempt"], g.user["id"]))
            saved += 1
            if res != "Non-reactive":
                reactive.append(t["name"])
        if not saved:
            raise RuleError("Choose at least one result.", back=back)
        audit("lab_donor_results", "bb_collection", cid, f"{saved} entered" + (f"; not clear: {', '.join(reactive)}" if reactive else ""))
        db.commit()
        flash(f"{saved} results entered. A second lab user must authorise them.", "success")
        return redirect(back)
    return render_template("blood_bank/lab_entry.html", c=c, state=state, released=released,
                           din_text=din_display(c["din"]), check=iso7064_check(c["din"]), abo_groups=ABO_GROUPS,
                           rh_types=RH_TYPES, results=TTI_RESULTS, source=result_source(db),
                           donor_group_text=donor_group_text)


@bp.route("/<int:cid>/authorise", methods=("POST",))
@requires("lab_donor_tests", "authorise")
def authorise(cid):
    """Authorise the entered results and grouping (each by someone other than who entered it), or return them."""
    db = get_db()
    c = _collection(db, cid)
    back = url_for("bblab.entry", cid=cid)
    state = tti_state(db, cid)
    choice = request.form.get("choice") or "authorise"
    picked = {int(x) for x in request.form.getlist("rid") if x.isdigit()}
    rows = [r for r in state["pending"] if not picked or r["id"] in picked]
    group = c["grouping_status"] == "Entered" and (not picked or request.form.get("grouping") == "1")
    if not rows and not group:
        raise RuleError("Nothing waits for authorisation.", back=back)
    me = g.user["id"]
    if any(r["entered_by"] == me for r in rows) or (group and c["grouped_by"] == me):
        raise RuleError("A result must be authorised by someone other than the person who entered it.", back=back)
    now = now_str()
    if choice == "return":
        note = " ".join((request.form.get("note") or "").split())[:200]
        if not note:
            raise RuleError("Give the reason for returning the results.", back=back)
        for r in rows:
            db.execute("""UPDATE bb_donation_tests SET status = 'Returned', authorised_by = ?, authorised_at = ?,
                          decision_note = ? WHERE id = ?""", (me, now, note, r["id"]))
        if group:
            db.execute("""UPDATE bb_collections SET abo_group = NULL, rh_d = NULL, grouping_status = NULL,
                          grouping_note = ? WHERE id = ?""", (f"Returned: {note}", cid))
        audit("lab_donor_return", "bb_collection", cid, note)
        db.commit()
        flash("Results returned for correction.", "success")
        return redirect(back)
    for r in rows:
        db.execute("UPDATE bb_donation_tests SET status = 'Authorised', authorised_by = ?, authorised_at = ? WHERE id = ?",
                   (me, now, r["id"]))
    if group:
        db.execute("""UPDATE bb_collections SET grouping_status = 'Authorised', grouping_authorised_by = ?,
                      grouping_authorised_at = ? WHERE id = ?""", (me, now, cid))
    reactive = [r["test_name"] for r in rows if r["result"] != "Non-reactive"]
    audit("lab_donor_authorise", "bb_collection", cid, f"{len(rows)} results" + (" + group" if group else ""))
    db.commit()
    if reactive:
        flash(f"Authorised. Reactive / indeterminate: {', '.join(reactive)} – the Blood Bank decides to block the "
              f"donor or repeat the test.", "error")
    else:
        flash("Results authorised.", "success")
    return redirect(back)
