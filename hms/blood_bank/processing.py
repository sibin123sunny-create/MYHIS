"""Blood Bank → Processing & Testing (phase 58b-2): component separation, ABO / Rh grouping, infection (TTI) testing,
the reactive-result decision and the two-person release.

- Separation: a whole-blood unit in quarantine becomes components (as many as the bag system has bags, no whole-blood
  product among them, not from an incomplete collection); the parent unit becomes Processed.
- Grouping: ABO / Rh recorded on the collection; the units' group comes only from it.
- TTI tests (`bb_tti_tests` master): one result per test and attempt in `bb_donation_tests`; results are never edited.
  A Reactive or Indeterminate result holds the donation until staff decide: **Block the donor** (every unit of the
  donation discarded, the donor blocked – permanent, or temporary for a number of days) or **Repeat the test** (the
  result stays on record and a new attempt can be entered). The latest attempt of each test counts.
- Release: every active test's latest result Non-reactive, grouping recorded and matching the donor's recorded group,
  by a user who entered none of the results or the grouping; quarantined units that have not expired become Available.
- Manual release (privilege `override`, two people): when results are still missing, one privileged user asks with a
  reason and a second, different privileged user verifies (`bb_manual_releases`); the units become Available marked
  `untested`. Never with a reactive / indeterminate latest result, a blocked donor or no ABO / Rh group. Results can
  still be entered afterwards; a later reactive result and *Block the donor* discards the released units too.

Blueprint `bbproc` (/blood-bank/processing, menu `bb_processing` view / edit / release / override).
"""
from datetime import datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..errors import RuleError
from ..modules import requires
from . import (
    ABO_GROUPS, BAG_COUNTS, RH_TYPES, TTI_RESULTS, apply_block, create_unit, din_display, donor_group_text,
    iso7064_check, now_str, result_source, separation_deadline,
)
from .collection import collection_row

bp = Blueprint("bbproc", __name__, url_prefix="/blood-bank/processing")

TABS = {"pending": "Waiting", "decision": "Reactive – decision needed", "released": "Released", "blocked": "Blocked"}


# ---------------- state of a donation's processing ----------------

def tti_state(db, cid):
    """Per test: the latest *authorised* result (or None), the authorised attempts, a result waiting for lab
    authorisation (`pending`) and the next attempt number; plus a summary. Only authorised results count
    (results entered directly in the Blood Bank are authorised when saved)."""
    tests = db.execute("SELECT * FROM bb_tti_tests WHERE active = 1 ORDER BY sort_order, id").fetchall()
    rows = db.execute("""SELECT r.*, u.full_name AS entered_name, du.full_name AS decided_name,
                                au.full_name AS authorised_name
                         FROM bb_donation_tests r LEFT JOIN users u ON u.id = r.entered_by
                         LEFT JOIN users du ON du.id = r.decided_by LEFT JOIN users au ON au.id = r.authorised_by
                         WHERE r.collection_id = ? ORDER BY r.test_id, r.attempt""", (cid,)).fetchall()
    by_test, pend, attempts = {}, {}, {}
    for r in rows:
        attempts[r["test_id"]] = max(attempts.get(r["test_id"], 0), r["attempt"])
        if r["status"] == "Authorised":
            by_test.setdefault(r["test_id"], []).append(r)
        elif r["status"] == "Entered":
            pend[r["test_id"]] = r

    def item(test, tid):
        hist = by_test.get(tid, [])
        return {"test": test, "latest": hist[-1] if hist else None, "history": hist, "pending": pend.get(tid),
                "next_attempt": attempts.get(tid, 0) + 1}
    items = [item(t, t["id"]) for t in tests]
    # results of tests switched off later still count when they were reactive
    active_ids = {t["id"] for t in tests}
    for tid, hist in by_test.items():
        if tid not in active_ids and hist[-1]["result"] != "Non-reactive":
            items.append(item({"id": tid, "code": hist[-1]["test_code"], "name": hist[-1]["test_name"], "method": None},
                              tid))
    blocked = any(r["decision"] == "Block" for hist in by_test.values() for r in hist)
    awaiting = [i for i in items if i["latest"] and i["latest"]["result"] != "Non-reactive" and not i["latest"]["decision"]]
    missing = [i for i in items if i["latest"] is None or (i["latest"]["result"] != "Non-reactive"
                                                           and i["latest"]["decision"] == "Repeat")]
    not_clear = [i for i in items if i["latest"] and i["latest"]["result"] != "Non-reactive"]
    return {"rows": items, "blocked": blocked, "awaiting": awaiting, "missing": missing, "not_clear": not_clear,
            "to_enter": [i for i in missing if not i["pending"]], "pending": [i["pending"] for i in items if i["pending"]],
            "all_clear": bool(items) and not missing and not not_clear}


def group_problem(c):
    if not c["abo_group"] or not c["rh_d"]:
        return "Record the ABO / Rh group first."
    if c["grouping_status"] != "Authorised":
        return "The laboratory has not authorised the blood group yet."
    return None


def release_problems(db, c, units, state, user_id):
    """Why the donation's quarantined units can't be released now (empty when they can)."""
    out = []
    if state["blocked"]:
        return ["The donor was blocked on a reactive result; the units are discarded."]
    untested = [u for u in units if u["status"] == "Available" and u["untested"]]
    if not any(u["status"] == "Quarantine" for u in units) and not untested:
        return ["No unit is waiting in quarantine."]
    if group_problem(c):
        out.append(group_problem(c))
    if state["not_clear"]:
        out.append("A reactive or indeterminate result is the latest result of a test.")
    elif state["missing"] and state["pending"]:
        out.append("The laboratory has not authorised every result yet.")
    elif state["missing"]:
        out.append("Enter every infection test result first.")
    if c["abo_group"] and c["blood_group"] and donor_group_text(c["abo_group"], c["rh_d"]) != c["blood_group"]:
        out.append(f"The tested group {donor_group_text(c['abo_group'], c['rh_d'])} differs from the donor's recorded "
                   f"group {c['blood_group']}. Repeat the grouping or correct the donor record.")
    entered = {r["entered_by"] for i in state["rows"] for r in i["history"]} | {c["grouped_by"]}
    if user_id in entered:
        out.append("Release must be done by someone who entered none of this donation's results or its grouping.")
    if not untested and all(u["expires_at"] < now_str() for u in units if u["status"] == "Quarantine"):
        out.append("Every unit waiting in quarantine has expired.")
    return out


def manual_problems(db, c, units, state):
    """Why the units can't be released manually (without complete results) – empty when they can."""
    if state["blocked"]:
        return ["The donor was blocked on a reactive result; the units are discarded."]
    if not any(u["status"] == "Quarantine" for u in units):
        return ["No unit is waiting in quarantine."]
    out = []
    if state["not_clear"]:
        out.append("A reactive or indeterminate result can't be released manually.")
    if group_problem(c):
        out.append(group_problem(c))
    elif c["blood_group"] and donor_group_text(c["abo_group"], c["rh_d"]) != c["blood_group"]:
        out.append(f"The tested group {donor_group_text(c['abo_group'], c['rh_d'])} differs from the donor's recorded "
                   f"group {c['blood_group']}. Repeat the grouping or correct the donor record.")
    if all(u["expires_at"] < now_str() for u in units if u["status"] == "Quarantine"):
        out.append("Every unit waiting in quarantine has expired.")
    return out


def _collection(db, cid):
    c = collection_row(db, cid)
    units = db.execute("SELECT * FROM bb_units WHERE collection_id = ? ORDER BY id", (cid,)).fetchall()
    return c, units


def worklist(db, tab):
    rows = db.execute("""SELECT c.*, d.donor_no, d.full_name AS donor_name, d.blood_group,
                                (SELECT COUNT(*) FROM bb_units u WHERE u.collection_id = c.id AND u.status = 'Quarantine') AS quarantined,
                                (SELECT COUNT(*) FROM bb_units u WHERE u.collection_id = c.id AND u.status = 'Available') AS available,
                                (SELECT COUNT(*) FROM bb_units u WHERE u.collection_id = c.id AND u.parent_unit_id IS NOT NULL) AS components,
                                (SELECT MAX(u.released_at) FROM bb_units u WHERE u.collection_id = c.id) AS released_at
                         FROM bb_collections c JOIN bb_donors d ON d.id = c.donor_id
                         WHERE c.outcome != 'Failed'
                         ORDER BY c.started_at DESC LIMIT 300""").fetchall()
    out = []
    for r in rows:
        st = tti_state(db, r["id"])
        item = dict(r, blocked=st["blocked"], awaiting=len(st["awaiting"]), done=sum(1 for i in st["rows"] if i["latest"]
                                                                                   and i["latest"]["result"] == "Non-reactive"),
                    total=len(st["rows"]))
        if tab == "blocked" and st["blocked"]:
            out.append(item)
        elif tab == "decision" and st["awaiting"] and not st["blocked"]:
            out.append(item)
        elif tab == "released" and r["released_at"] and not st["blocked"]:
            out.append(item)
        elif tab == "pending" and r["quarantined"] and not st["blocked"] and not st["awaiting"]:
            out.append(item)
    return out


@bp.route("/")
@requires("bb_processing", "view")
def index():
    db = get_db()
    tab = request.args.get("tab") if request.args.get("tab") in TABS else "pending"
    counts = {"decision": len(worklist(db, "decision"))}
    return render_template("blood_bank/processing_list.html", rows=worklist(db, tab), tab=tab, tabs=TABS,
                           counts=counts, din_display=din_display)


@bp.route("/<int:cid>")
@requires("bb_processing", "view")
def view(cid):
    db = get_db()
    c, units = _collection(db, cid)
    if c["outcome"] == "Failed":
        raise RuleError("A failed collection has no blood to process.", back=url_for("bbcollect.view", cid=cid))
    state = tti_state(db, cid)
    parent = next((u for u in units if u["parent_unit_id"] is None), None)
    components = db.execute("""SELECT * FROM bb_isbt_products WHERE active = 1 AND is_whole_blood = 0
                               ORDER BY sort_order, product_code""").fetchall()
    max_parts = BAG_COUNTS.get(c["bag_system"], 1)
    can_separate = (parent is not None and parent["status"] == "Quarantine" and c["outcome"] == "Complete"
                    and max_parts > 1 and not state["blocked"] and parent["expires_at"] >= now_str())
    problems = release_problems(db, c, units, state, g.user["id"])
    deadlines = {p["id"]: separation_deadline(c["started_at"], p) for p in components}
    manual = db.execute("""SELECT m.*, ru.full_name AS requested_name, vu.full_name AS verified_name
                           FROM bb_manual_releases m LEFT JOIN users ru ON ru.id = m.requested_by
                           LEFT JOIN users vu ON vu.id = m.verified_by
                           WHERE m.collection_id = ? ORDER BY m.id DESC""", (cid,)).fetchall()
    pending = next((m for m in manual if m["status"] == "Pending"), None)
    return render_template("blood_bank/processing_view.html", manual=manual, pending=pending, deadlines=deadlines,
                           source=result_source(db),
                           manual_problems=manual_problems(db, c, units, state), c=c, units=units, state=state, parent=parent,
                           components=components, max_parts=max_parts, can_separate=can_separate, problems=problems,
                           din_text=din_display(c["din"]), check=iso7064_check(c["din"]), abo_groups=ABO_GROUPS,
                           rh_types=RH_TYPES, results=TTI_RESULTS, now=now_str(),
                           donor_group_text=donor_group_text)


@bp.route("/<int:cid>/separate", methods=("POST",))
@requires("bb_processing", "edit")
def separate(cid):
    db = get_db()
    c, units = _collection(db, cid)
    back = url_for("bbproc.view", cid=cid)
    state = tti_state(db, cid)
    parent = next((u for u in units if u["parent_unit_id"] is None), None)
    if state["blocked"]:
        raise RuleError("The donor was blocked on a reactive result; the units are discarded.", back=back)
    if parent is None or parent["status"] != "Quarantine":
        raise RuleError("Only a whole-blood unit still in quarantine can be separated.", back=back)
    if c["outcome"] != "Complete":
        raise RuleError("An incomplete collection is not separated into components.", back=back)
    if parent["expires_at"] < now_str():
        raise RuleError("The unit has expired.", back=back)
    max_parts = BAG_COUNTS.get(c["bag_system"], 1)
    chosen = []
    for pid in request.form.getlist("product_id"):
        if not pid.isdigit():
            continue
        prod = db.execute("SELECT * FROM bb_isbt_products WHERE id = ? AND active = 1 AND is_whole_blood = 0",
                          (int(pid),)).fetchone()
        if prod is None:
            raise RuleError("Choose active component products only.", back=back)
        vol = request.form.get(f"volume_{pid}", type=int)
        if vol is None or not 1 <= vol <= 1000:
            raise RuleError(f"Enter the volume of {prod['name']}.", back=back)
        chosen.append((prod, vol))
    if len(chosen) < 2:
        raise RuleError("Choose at least two components.", back=back)
    if len(chosen) > max_parts:
        raise RuleError(f"A {c['bag_system'].lower()} bag gives at most {max_parts} components.", back=back)
    if sum(v for _p, v in chosen) > (parent["volume_ml"] or 0):
        raise RuleError("The components hold more than the collected volume.", back=back)
    for prod, _v in chosen:
        deadline = separation_deadline(c["started_at"], prod)
        if deadline and now_str() > deadline:
            raise RuleError(f"{prod['name']} must be separated within {prod['separation_hours']} hours of collection "
                            f"(by {deadline[:16]}). Choose another product.", back=back)
    for prod, vol in chosen:
        create_unit(db, c, prod, vol, parent_id=parent["id"], user_id=g.user["id"])
    db.execute("UPDATE bb_units SET status = 'Processed' WHERE id = ?", (parent["id"],))
    audit("separate", "bb_collection", cid, ", ".join(p["product_code"] for p, _v in chosen))
    db.commit()
    flash(f"Separated into {len(chosen)} components.", "success")
    return redirect(back)


@bp.route("/<int:cid>/grouping", methods=("POST",))
@requires("bb_processing", "edit")
def grouping(cid):
    db = get_db()
    c, units = _collection(db, cid)
    back = url_for("bbproc.view", cid=cid)
    if any(u["status"] not in ("Quarantine", "Processed", "Discarded") for u in units):
        raise RuleError("The units are already released; the group can't be changed.", back=back)
    if result_source(db) != "Blood Bank":
        raise RuleError("Results are entered and authorised in the Laboratory (Donor Tests).", back=back)
    abo, rh = request.form.get("abo_group") or "", request.form.get("rh_d") or ""
    note = " ".join((request.form.get("grouping_note") or "").split())[:200] or None
    if abo not in ABO_GROUPS or rh not in RH_TYPES:
        raise RuleError("Choose the ABO group and the Rh D type.", back=back)
    now = now_str()
    db.execute("""UPDATE bb_collections SET abo_group = ?, rh_d = ?, grouping_note = ?, grouped_at = ?, grouped_by = ?,
                  grouping_status = 'Authorised', grouping_authorised_by = ?, grouping_authorised_at = ?
                  WHERE id = ?""", (abo, rh, note, now, g.user["id"], g.user["id"], now, cid))
    audit("grouping", "bb_collection", cid, donor_group_text(abo, rh))
    db.commit()
    flash(f"Blood group {donor_group_text(abo, rh)} recorded.", "success")
    return redirect(back)


@bp.route("/<int:cid>/results", methods=("POST",))
@requires("bb_processing", "edit")
def results(cid):
    """Enter infection test results: only for tests without a result or whose last result is to be repeated."""
    db = get_db()
    c, units = _collection(db, cid)
    back = url_for("bbproc.view", cid=cid)
    state = tti_state(db, cid)
    if result_source(db) != "Blood Bank":
        raise RuleError("Results are entered and authorised in the Laboratory (Donor Tests).", back=back)
    if state["blocked"]:
        raise RuleError("The donor was blocked on a reactive result; the units are discarded.", back=back)
    if any(u["status"] == "Available" and not u["untested"] for u in units):
        raise RuleError("The units are already released.", back=back)
    open_items = state["to_enter"]
    saved, reactive = 0, []
    for i in open_items:
        t = i["test"]
        res = request.form.get(f"result_{t['id']}") or ""
        if not res:
            continue
        if res not in TTI_RESULTS:
            raise RuleError("Choose Non-reactive, Reactive or Indeterminate.", back=back)
        if res != "Non-reactive" and request.form.get(f"confirm_{t['id']}") != "1":
            raise RuleError(f"Tick the confirmation for the {res.lower()} {t['name']} result.", back=back)
        db.execute("""INSERT INTO bb_donation_tests (donation_id, collection_id, test_id, test_code, test_name, result,
                                                     attempt, entered_by, status, authorised_by, authorised_at)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Authorised', ?, ?)""",
                   (c["donation_id"], cid, t["id"], t["code"], t["name"], res, i["next_attempt"], g.user["id"],
                    g.user["id"], now_str()))
        saved += 1
        if res != "Non-reactive":
            reactive.append(t["name"])
    if not saved:
        raise RuleError("Choose at least one result.", back=back)
    audit("tti_results", "bb_collection", cid, f"{saved} results" + (f"; not clear: {', '.join(reactive)}" if reactive else ""))
    db.commit()
    if reactive:
        flash(f"Reactive / indeterminate result: {', '.join(reactive)}. The blood stays in quarantine – choose "
              f"Block the donor or Repeat the test.", "error")
    else:
        flash(f"{saved} results saved.", "success")
    return redirect(back)


@bp.route("/<int:cid>/decision/<int:rid>", methods=("POST",))
@requires("bb_processing", "edit")
def decision(cid, rid):
    """Reactive / indeterminate result: block the donor (discard the donation's units) or repeat the test."""
    db = get_db()
    c, units = _collection(db, cid)
    back = url_for("bbproc.view", cid=cid)
    r = db.execute("SELECT * FROM bb_donation_tests WHERE id = ? AND collection_id = ?", (rid, cid)).fetchone()
    if r is None:
        abort(404)
    state = tti_state(db, cid)
    if state["blocked"]:
        raise RuleError("The donor was blocked on a reactive result; the units are discarded.", back=back)
    latest = next((i["latest"] for i in state["rows"] if i["latest"] and i["latest"]["id"] == rid), None)
    if latest is None or latest["result"] == "Non-reactive" or latest["decision"]:
        raise RuleError("This result needs no decision.", back=back)
    choice = request.form.get("choice")
    note = " ".join((request.form.get("note") or "").split())[:200] or None
    if choice == "repeat":
        db.execute("""UPDATE bb_donation_tests SET decision = 'Repeat', decision_note = ?, decided_at = ?, decided_by = ?
                      WHERE id = ?""", (note, now_str(), g.user["id"], rid))
        audit("tti_repeat", "bb_collection", cid, r["test_name"])
        db.commit()
        flash(f"{r['test_name']}: repeat the test and enter the new result.", "success")
        return redirect(back)
    if choice != "block":
        raise RuleError("Choose Block the donor or Repeat the test.", back=back)
    block_type = request.form.get("block_type") or "Permanent"
    days = request.form.get("block_days", type=int)
    if block_type not in ("Permanent", "Temporary"):
        raise RuleError("Choose a permanent or temporary block.", back=back)
    if block_type == "Temporary" and (not days or not 1 <= days <= 3650):
        raise RuleError("Enter the number of days for a temporary block.", back=back)
    reason = note or f"TTI {r['result'].lower()}: {r['test_name']}"
    db.execute("""UPDATE bb_donation_tests SET decision = 'Block', decision_note = ?, decided_at = ?, decided_by = ?
                  WHERE id = ?""", (reason, now_str(), g.user["id"], rid))
    # reserved units (released untested) lose their cross-match; issued / transfused ones are recalled (58c-2)
    for x in db.execute("""SELECT x.id FROM bb_crossmatches x JOIN bb_units u ON u.id = x.unit_id
                           WHERE u.collection_id = ? AND u.status = 'Reserved' AND x.status != 'Cancelled'""", (cid,)).fetchall():
        db.execute("UPDATE bb_crossmatches SET status = 'Cancelled', note = 'Donor blocked: unit discarded' WHERE id = ?",
                   (x["id"],))
    discarded = db.execute("""UPDATE bb_units SET status = 'Discarded', discarded_at = ?, discarded_by = ?, discard_reason = ?
                              WHERE collection_id = ? AND status IN ('Quarantine', 'Available', 'Reserved')""",
                           (now_str(), g.user["id"], reason, cid)).rowcount
    recalled = db.execute("""UPDATE bb_units SET recall_at = ?, recall_reason = ?
                             WHERE collection_id = ? AND status IN ('Issued', 'Transfused') AND recall_at IS NULL""",
                          (now_str(), reason, cid)).rowcount
    if recalled:
        flash(f"{recalled} units of this donation were already issued or transfused: they are flagged for recall – "
              f"inform the patients' doctors.", "error")
    apply_block(db, c["donor_id"], block_type, reason, days=days, source="TTI reactive",
                donation_id=c["donation_id"], user_id=g.user["id"])
    audit("tti_block", "bb_collection", cid, f"{block_type}: {reason}; {discarded} units discarded")
    db.commit()
    flash(f"Donor blocked ({block_type.lower()}) and {discarded} units discarded.", "error")
    return redirect(back)


@bp.route("/<int:cid>/release", methods=("POST",))
@requires("bb_processing", "release")
def release(cid):
    db = get_db()
    c, units = _collection(db, cid)
    back = url_for("bbproc.view", cid=cid)
    state = tti_state(db, cid)
    problems = release_problems(db, c, units, state, g.user["id"])
    if problems:
        raise RuleError(" ".join(problems), back=back)
    now = now_str()
    n = db.execute("""UPDATE bb_units SET status = 'Available', abo_group = ?, rh_d = ?, released_at = ?, released_by = ?
                      WHERE collection_id = ? AND status = 'Quarantine' AND expires_at >= ?""",
                   (c["abo_group"], c["rh_d"], now, g.user["id"], cid, now)).rowcount
    # units released manually before testing: the complete, non-reactive results now confirm them
    n += db.execute("UPDATE bb_units SET untested = 0 WHERE collection_id = ? AND status = 'Available' AND untested = 1",
                    (cid,)).rowcount
    if not c["blood_group"]:
        db.execute("UPDATE bb_donors SET blood_group = ? WHERE id = ?",
                   (donor_group_text(c["abo_group"], c["rh_d"]), c["donor_id"]))
    audit("release", "bb_collection", cid, f"{n} units")
    db.commit()
    flash(f"{n} units released to blood stock.", "success")
    return redirect(back)


@bp.route("/<int:cid>/manual", methods=("POST",))
@requires("bb_processing", "override")
def manual_request(cid):
    """First person of a manual release: ask, with the reason, to move the units out of quarantine untested."""
    db = get_db()
    c, units = _collection(db, cid)
    back = url_for("bbproc.view", cid=cid)
    state = tti_state(db, cid)
    problems = manual_problems(db, c, units, state)
    if problems:
        raise RuleError(" ".join(problems), back=back)
    if state["all_clear"]:
        raise RuleError("Every test is non-reactive: use the normal release.", back=back)
    if db.execute("SELECT 1 FROM bb_manual_releases WHERE collection_id = ? AND status = 'Pending'", (cid,)).fetchone():
        raise RuleError("A manual release is already waiting for verification.", back=back)
    reason = " ".join((request.form.get("reason") or "").split())[:300]
    if len(reason) < 5:
        raise RuleError("Give the reason for releasing the blood before the tests are complete.", back=back)
    mid = db.execute("""INSERT INTO bb_manual_releases (collection_id, reason, requested_by, requested_at)
                        VALUES (?, ?, ?, ?)""", (cid, reason, g.user["id"], now_str())).lastrowid
    audit("manual_release_request", "bb_collection", cid, reason)
    db.commit()
    flash("Manual release requested. A second authorised person must verify it.", "success")
    return redirect(back)


@bp.route("/<int:cid>/manual/<int:mid>", methods=("POST",))
@requires("bb_processing", "override")
def manual_verify(cid, mid):
    """Second person: verify (units released, marked untested) or reject; the requester may withdraw."""
    db = get_db()
    c, units = _collection(db, cid)
    back = url_for("bbproc.view", cid=cid)
    m = db.execute("SELECT * FROM bb_manual_releases WHERE id = ? AND collection_id = ?", (mid, cid)).fetchone()
    if m is None:
        abort(404)
    if m["status"] != "Pending":
        raise RuleError("This manual release was already decided.", back=back)
    choice = request.form.get("choice")
    note = " ".join((request.form.get("note") or "").split())[:300] or None
    if choice == "withdraw":
        if m["requested_by"] != g.user["id"]:
            raise RuleError("Only the person who asked can withdraw the request.", back=back)
        db.execute("UPDATE bb_manual_releases SET status = 'Withdrawn', verified_at = ?, verify_note = ? WHERE id = ?",
                   (now_str(), note, mid))
        audit("manual_release_withdraw", "bb_collection", cid)
        db.commit()
        flash("Manual release request withdrawn.", "success")
        return redirect(back)
    if m["requested_by"] == g.user["id"]:
        raise RuleError("A second person must verify the manual release.", back=back)
    if choice == "reject":
        if not note:
            raise RuleError("Give the reason for rejecting.", back=back)
        db.execute("""UPDATE bb_manual_releases SET status = 'Rejected', verified_by = ?, verified_at = ?, verify_note = ?
                      WHERE id = ?""", (g.user["id"], now_str(), note, mid))
        audit("manual_release_reject", "bb_collection", cid, note)
        db.commit()
        flash("Manual release rejected. The blood stays in quarantine.", "success")
        return redirect(back)
    if choice != "approve":
        raise RuleError("Choose Verify or Reject.", back=back)
    state = tti_state(db, cid)
    problems = manual_problems(db, c, units, state)
    if problems:
        raise RuleError(" ".join(problems), back=back)
    now = now_str()
    n = db.execute("""UPDATE bb_units SET status = 'Available', abo_group = ?, rh_d = ?, released_at = ?, released_by = ?,
                                          untested = 1, manual_release_id = ?
                      WHERE collection_id = ? AND status = 'Quarantine' AND expires_at >= ?""",
                   (c["abo_group"], c["rh_d"], now, g.user["id"], mid, cid, now)).rowcount
    db.execute("""UPDATE bb_manual_releases SET status = 'Verified', verified_by = ?, verified_at = ?, verify_note = ?
                  WHERE id = ?""", (g.user["id"], now, note, mid))
    audit("manual_release_verify", "bb_collection", cid, f"{n} units untested")
    db.commit()
    flash(f"{n} units released before the tests are complete (marked untested).", "success")
    return redirect(back)
