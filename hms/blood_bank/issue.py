"""Blood Bank → issue to the ward (phase 58c-2): issue reserved, cross-matched units; emergency issue without
cross-match; the issue slip; returns; charging; and the blood bank's follow-up of transfusion reactions.

- Issue: request open, consent confirmed (or Emergency), the unit Reserved for this request with an authorised
  compatible cross-match on a still-valid sample, not expired, not recalled; a unit released untested needs an
  explicit acknowledgement. Guarded `Reserved → Issued`; `bb_issues` row with the receiver's name.
- Emergency issue (privilege `override`, Emergency requests): no sample / cross-match needed; group O red cells
  (RhD-negative unless the patient is a known RhD-positive group, a male, or 50 or older – BSH / AABB practice),
  group AB plasma, any platelets / cryoprecipitate; the reason is recorded and the cross-match is done afterwards.
- Charge on issue: the product's linked service (`bb_isbt_products.service_id`) is ordered on the request's visit
  (`orders.place_services(repeat=True)`; inpatients straight onto the IP account). A billing refusal (no service,
  final bill prepared, no visit) never blocks the issue: `charge_note` says *not charged*.
- Return (unit not started): within `bb_settings.return_minutes` with the cold chain kept → back to stock, else
  discarded; the charge is reversed (IP account line removed; an unbilled OP order cancelled; a billed OP order is
  noted for a refund at the front office).
- Reactions reported at the bedside are investigated and closed here.

Blueprint `bbissue` (/blood-bank/issue, menu `bb_requests`: issue, override, edit).
"""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..diagnostics import next_no
from ..errors import RuleError
from ..modules import requires
from . import (
    REACTION_SEVERITIES, REACTION_TYPES, bb_setting, compatible, din_display, donor_group_text, iso7064_check,
    now_str, patient_group,
)
from .requests import _open_request, get_request, request_state, sample_valid

bp = Blueprint("bbissue", __name__, url_prefix="/blood-bank/issue")


def unit_row(db, uid):
    return db.execute("""SELECT u.*, p.category, p.service_id FROM bb_units u
                         JOIN bb_isbt_products p ON p.id = u.isbt_product_id WHERE u.id = ?""", (uid,)).fetchone()


def charge(db, r, u, issue_no):
    """Order the product's service on the request's visit; (order id or None, note)."""
    if not u["service_id"]:
        return None, "Not charged: the product has no linked service (Blood Bank Setup → ISBT Products)."
    if not r["encounter_id"]:
        return None, "Not charged: the request has no visit."
    e = db.execute("SELECT * FROM encounters WHERE id = ?", (r["encounter_id"],)).fetchone()
    from ..ipd import can_order, post_orders
    from ..orders import place_services
    ok, msg = can_order(db, e)
    if not ok:
        return None, f"Not charged: {msg}"
    _no, placed, errors = place_services(db, e, [(u["service_id"], 1, "Routine", f"Blood unit {issue_no}")], repeat=True)
    if errors or not placed:
        return None, "Not charged: " + " ".join(errors or ["the service could not be ordered."])
    if e["encounter_type"] == "IP":
        post_orders(db, e, placed)
    return placed[0], None


def uncharge(db, iss):
    """Reverse an issue's charge; returns a note when it must be refunded by hand."""
    if not iss["order_id"]:
        return None
    o = db.execute("SELECT * FROM service_orders WHERE id = ?", (iss["order_id"],)).fetchone()
    if o is None or o["status"] == "Cancelled":
        return None
    if o["bill_id"]:
        bill = db.execute("SELECT bill_type FROM bills WHERE id = ?", (o["bill_id"],)).fetchone()
        if bill and bill["bill_type"] == "IP":
            from ..ipd import unpost_order
            ok, msg = unpost_order(db, o)
            if not ok:
                return f"Charge kept: {msg}"
        else:
            return "Already billed: refund it at the front office."
    db.execute("""UPDATE service_orders SET status = 'Cancelled', cancelled_by = ?, cancelled_at = datetime('now', 'localtime'),
                  cancel_reason = 'Blood unit returned' WHERE id = ?""", (g.user["id"], o["id"]))
    return None


def emergency_allowed(db, r, u):
    """Can this unit be given without cross-match (emergency)? (ok, why-not)."""
    pg = patient_group(db, r["patient_id"])
    cat = u["category"]
    if cat in ("Red Cells", "Whole Blood"):
        if cat == "Whole Blood" or u["abo_group"] != "O":
            return False, "Emergency red cells must be group O."
        if pg["abo"] and not pg["conflict"]:
            return compatible("Red Cells", pg["abo"], pg["rh"], u["abo_group"], u["rh_d"])[0], \
                "RhD-negative patient: RhD-negative red cells only."
        if u["rh_d"] != "Negative":
            p = db.execute("SELECT gender, date_of_birth FROM patients WHERE id = ?", (r["patient_id"],)).fetchone()
            age = None
            try:
                dob = date.fromisoformat((p["date_of_birth"] or "")[:10])
                age = (date.today() - dob).days // 365
            except ValueError:
                pass
            if not (p["gender"] == "Male" or (age is not None and age >= 50)):
                return False, "Group unknown: O RhD-negative red cells for women under 50 and patients of unknown age."
        return True, None
    if cat == "Plasma":
        return u["abo_group"] == "AB", "Emergency plasma must be group AB."
    return True, None


def _issue_row(db, r, u, xid, received, emergency=0, reason=None, untested_ack=0):
    issue_no = next_no(db, "bb_issues", "issue_no", "BIS")
    order_id, note = charge(db, r, u, issue_no)
    return db.execute("""INSERT INTO bb_issues (issue_no, request_id, unit_id, crossmatch_id, patient_id, encounter_id,
                                                emergency, emergency_reason, untested_ack, received_by_name, issued_by,
                                                order_id, charge_note)
                         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                      (issue_no, r["id"], u["id"], xid, r["patient_id"], r["encounter_id"], emergency, reason,
                       untested_ack, received, g.user["id"], order_id, note)).lastrowid


def _received(back):
    who = " ".join((request.form.get("received_by_name") or "").split())[:80]
    if not who:
        raise RuleError("Enter who collects the blood from the blood bank.", back=back)
    return who


@bp.route("/request/<int:rid>", methods=("POST",))
@requires("bb_requests", "issue")
def issue(rid):
    db = get_db()
    r = _open_request(db, rid)
    back = url_for("bbreqdoc.view", rid=rid)
    if not r["consent_confirmed"] and r["priority"] != "Emergency":
        raise RuleError("The transfusion consent is not confirmed.", back=back)
    received = _received(back)
    ids = [int(x) for x in request.form.getlist("xm_id") if x.isdigit()]
    if not ids:
        raise RuleError("Tick the units to issue.", back=back)
    now = now_str()
    issued = []
    for xid in ids:
        x = db.execute("""SELECT x.*, s.taken_at FROM bb_crossmatches x JOIN bb_patient_samples s ON s.id = x.sample_id
                          WHERE x.id = ? AND x.request_id = ?""", (xid, rid)).fetchone()
        if x is None or x["status"] != "Authorised" or x["result"] != "Compatible":
            raise RuleError("Only units with an authorised compatible cross-match can be issued.", back=back)
        if not sample_valid(db, x):
            raise RuleError("The patient's sample has expired: send a new sample.", back=back)
        u = unit_row(db, x["unit_id"])
        label = f"{din_display(u['din'])} {u['product_code']}"
        if u["expires_at"] < now:
            raise RuleError(f"Unit {label} has expired.", back=back)
        if u["recall_at"]:
            raise RuleError(f"Unit {label} is recalled: {u['recall_reason']}", back=back)
        if u["untested"] and request.form.get(f"untested_{xid}") != "1":
            raise RuleError(f"Unit {label} was released before testing was complete: tick the acknowledgement.", back=back)
        if db.execute("UPDATE bb_units SET status = 'Issued' WHERE id = ? AND status = 'Reserved'", (u["id"],)).rowcount != 1:
            raise RuleError(f"Unit {label} is no longer reserved.", back=back)
        issued.append(_issue_row(db, r, u, xid, received, untested_ack=1 if u["untested"] else 0))
    audit("issue", "bb_request", rid, f"{len(issued)} units to {received}")
    db.commit()
    flash(f"{len(issued)} units issued. Print the issue slip to go with the blood.", "success")
    return redirect(url_for("bbissue.slip", rid=rid, ids=",".join(map(str, issued))))


@bp.route("/request/<int:rid>/emergency", methods=("POST",))
@requires("bb_requests", "override")
def emergency(rid):
    db = get_db()
    r = _open_request(db, rid)
    back = url_for("bbreqdoc.view", rid=rid)
    if r["priority"] != "Emergency":
        raise RuleError("Emergency issue is only for Emergency requests.", back=back)
    reason = " ".join((request.form.get("reason") or "").split())[:300]
    if len(reason) < 5:
        raise RuleError("Give the clinical reason for issuing blood without cross-match.", back=back)
    received = _received(back)
    ids = [int(x) for x in request.form.getlist("unit_id") if x.isdigit()]
    if not ids:
        raise RuleError("Tick the units to issue.", back=back)
    issued = []
    for uid in ids:
        u = unit_row(db, uid)
        if u is None or u["status"] != "Available" or u["expires_at"] < now_str() or u["recall_at"]:
            raise RuleError("A chosen unit is no longer available.", back=back)
        ok, why = emergency_allowed(db, r, u)
        if not ok:
            raise RuleError(why, back=back)
        if u["untested"] and request.form.get(f"untested_{uid}") != "1":
            raise RuleError("A unit released before testing was complete needs the acknowledgement.", back=back)
        if db.execute("UPDATE bb_units SET status = 'Issued' WHERE id = ? AND status = 'Available'", (uid,)).rowcount != 1:
            raise RuleError("A chosen unit was just taken by someone else.", back=back)
        issued.append(_issue_row(db, r, u, None, received, emergency=1, reason=reason,
                                 untested_ack=1 if u["untested"] else 0))
    audit("emergency_issue", "bb_request", rid, f"{len(issued)} units: {reason}")
    db.commit()
    flash(f"{len(issued)} units issued without cross-match. Send a sample: the cross-match is done afterwards.", "error")
    return redirect(url_for("bbissue.slip", rid=rid, ids=",".join(map(str, issued))))


def emergency_units(db, r):
    """Units in stock that may go out without cross-match for this request."""
    rows = db.execute("""SELECT u.*, p.category FROM bb_units u JOIN bb_isbt_products p ON p.id = u.isbt_product_id
                         WHERE u.status = 'Available' AND u.expires_at >= ? AND u.recall_at IS NULL
                           AND p.category IN (SELECT category FROM bb_request_items WHERE request_id = ?)
                         ORDER BY p.category, u.rh_d DESC, u.expires_at""", (now_str(), r["id"])).fetchall()
    return [u for u in rows if emergency_allowed(db, r, u)[0]]


@bp.route("/request/<int:rid>/slip")
@requires("bb_requests", "view")
def slip(rid):
    """Issue slip for the units just issued (or every issue of the request), with the bedside checks; audited."""
    db = get_db()
    r = get_request(db, rid)
    ids = [int(x) for x in (request.args.get("ids") or "").split(",") if x.isdigit()]
    sql = """SELECT i.*, u.din, u.product_code, u.product_name, u.abo_group, u.rh_d, u.expires_at, u.volume_ml,
                    x.method, x.result, us.full_name AS issued_name
             FROM bb_issues i JOIN bb_units u ON u.id = i.unit_id LEFT JOIN bb_crossmatches x ON x.id = i.crossmatch_id
             LEFT JOIN users us ON us.id = i.issued_by WHERE i.request_id = ?"""
    rows = db.execute(sql + (f" AND i.id IN ({','.join('?' * len(ids))})" if ids else "") + " ORDER BY i.id",
                      (rid, *ids)).fetchall()
    pg = patient_group(db, r["patient_id"])
    audit("print_slip", "bb_request", rid)
    db.commit()
    return render_template("blood_bank/issue_slip.html", r=r, rows=rows, pg=pg, din_display=din_display,
                           donor_group_text=donor_group_text, check=iso7064_check,
                           autoprint=not request.args.get("preview"),
                           completion=bb_setting(db, "completion_hours") or 4)


@bp.route("/<int:iid>/return", methods=("POST",))
@requires("bb_requests", "edit")
def return_unit(iid):
    db = get_db()
    i = db.execute("SELECT * FROM bb_issues WHERE id = ?", (iid,)).fetchone()
    if i is None:
        abort(404)
    back = url_for("bbreqdoc.view", rid=i["request_id"])
    if i["status"] != "Issued":
        raise RuleError("Only a unit not yet started can be returned.", back=back)
    reason = " ".join((request.form.get("reason") or "").split())[:200]
    if not reason:
        raise RuleError("Give the reason for the return.", back=back)
    limit = bb_setting(db, "return_minutes") or 30
    issued = datetime.strptime(i["issued_at"][:19], "%Y-%m-%d %H:%M:%S")
    in_time = datetime.now() - issued <= timedelta(minutes=limit)
    u = unit_row(db, i["unit_id"])
    to_stock = in_time and request.form.get("cold_chain") == "1" and u["expires_at"] >= now_str() and not u["recall_at"]
    if to_stock:
        db.execute("UPDATE bb_units SET status = 'Available' WHERE id = ?", (u["id"],))
        if i["crossmatch_id"]:
            db.execute("UPDATE bb_crossmatches SET status = 'Cancelled', note = 'Unit returned' WHERE id = ?",
                       (i["crossmatch_id"],))
    else:
        why = "Returned after %s minutes" % limit if not in_time else "Returned: storage not assured"
        db.execute("""UPDATE bb_units SET status = 'Discarded', discarded_at = ?, discarded_by = ?, discard_reason = ?
                      WHERE id = ?""", (now_str(), g.user["id"], f"{why} – {reason}", u["id"]))
    note = uncharge(db, i)
    db.execute("""UPDATE bb_issues SET status = 'Returned', returned_at = ?, returned_by = ?, return_reason = ?,
                  returned_to_stock = ?, charge_note = COALESCE(?, charge_note) WHERE id = ?""",
               (now_str(), g.user["id"], reason, 1 if to_stock else 0, note, iid))
    audit("return_unit", "bb_request", i["request_id"], f"{i['issue_no']}: {'stock' if to_stock else 'discarded'}")
    db.commit()
    flash(("Unit back in stock." if to_stock else "Unit discarded: returned too late or storage not assured.")
          + (f" {note}" if note else ""), "success" if to_stock else "error")
    return redirect(back)


@bp.route("/request/<int:rid>/complete", methods=("POST",))
@requires("bb_requests", "edit")
def complete(rid):
    """Close a request: reserved units not issued go back to stock."""
    db = get_db()
    r = _open_request(db, rid)
    from .requests import _free_units
    _free_units(db, rid, "Request completed")
    db.execute("UPDATE bb_requests SET status = 'Completed', closed_at = ?, closed_by = ? WHERE id = ?",
               (now_str(), g.user["id"], rid))
    audit("complete", "bb_request", rid)
    db.commit()
    flash("Blood request completed.", "success")
    return redirect(url_for("bbreqdoc.view", rid=r["id"]))


@bp.route("/reactions")
@requires("bb_requests", "view")
def reactions():
    db = get_db()
    show = request.args.get("show") if request.args.get("show") in ("open", "all") else "open"
    rows = db.execute(f"""SELECT x.*, i.issue_no, i.request_id, u.din, u.product_code, p.full_name AS patient_name, p.mrn,
                                 ru.full_name AS reported_name
                          FROM bb_reactions x JOIN bb_issues i ON i.id = x.issue_id JOIN bb_units u ON u.id = i.unit_id
                          JOIN patients p ON p.id = x.patient_id LEFT JOIN users ru ON ru.id = x.reported_by
                          {"WHERE x.status = 'Open'" if show == 'open' else ''} ORDER BY x.reported_at DESC LIMIT 300""").fetchall()
    return render_template("blood_bank/reactions.html", rows=rows, show=show, din_display=din_display)


@bp.route("/reactions/<int:xid>", methods=("GET", "POST"))
@requires("bb_requests", "view")
def reaction(xid):
    db = get_db()
    x = db.execute("""SELECT x.*, i.issue_no, i.request_id, i.unit_id, u.din, u.product_code, u.product_name,
                             p.full_name AS patient_name, p.mrn, ru.full_name AS reported_name, cu.full_name AS closed_name
                      FROM bb_reactions x JOIN bb_issues i ON i.id = x.issue_id JOIN bb_units u ON u.id = i.unit_id
                      JOIN patients p ON p.id = x.patient_id LEFT JOIN users ru ON ru.id = x.reported_by
                      LEFT JOIN users cu ON cu.id = x.closed_by WHERE x.id = ?""", (xid,)).fetchone()
    if x is None:
        abort(404)
    if request.method == "POST":
        from ..modules import require
        require("bb_requests", "edit")
        back = url_for("bbissue.reaction", xid=xid)
        if x["status"] != "Open":
            raise RuleError("This reaction is already closed.", back=back)
        inv = " ".join((request.form.get("investigation") or "").split())[:1000]
        outcome = " ".join((request.form.get("outcome") or "").split())[:300]
        if not inv or not outcome:
            raise RuleError("Record the investigation and the outcome before closing.", back=back)
        db.execute("""UPDATE bb_reactions SET status = 'Closed', investigation = ?, outcome = ?, closed_at = ?, closed_by = ?
                      WHERE id = ?""", (inv, outcome, now_str(), g.user["id"], xid))
        audit("close_reaction", "bb_reaction", xid)
        db.commit()
        flash("Reaction investigation closed.", "success")
        return redirect(back)
    vitals = db.execute("SELECT * FROM bb_transfusion_vitals WHERE issue_id = ? ORDER BY recorded_at",
                        (x["issue_id"],)).fetchall()
    return render_template("blood_bank/reaction.html", x=x, vitals=vitals, din_display=din_display)
