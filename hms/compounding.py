"""IV admixture and TPN compounding (CP4).

Pharmacy compounding queue: an order is Requested → Verified (pharmacist reviews the order / calculations) → Prepared
(the preparer records the ingredient lots) → Released (a second pharmacist checks the preparation; never the preparer)
with a label and a beyond-use date; it can be cancelled with a reason before release. IV admixtures are made for an
inpatient's IV medication (drug and dose, diluent, final volume, rate, stability in hours); TPN is ordered by the doctor
on the IP chart (`tpndoc.order`) per kg of weight.

TPN figures are computed, never stored:
- volume = fluid mL/kg × weight; amino acid, dextrose and lipid grams = g/kg × weight;
- kcal = amino acid × 4 + dextrose × 3.4 + lipid × 10 (per gram);
- glucose infusion rate (mg/kg/min) = dextrose g × 1000 / weight / (hours × 60);
- osmolarity (mOsm/L) = (dextrose g × 5 + amino acid g × 10 + cation mEq × 2) / litres – cations Na, K (1 mEq/mmol),
  Ca, Mg (2 mEq/mmol); peripheral routes are flagged above 900 mOsm/L;
- calcium-phosphate screen: Ca (mEq/L) × phosphate (mmol/L) above 200 is flagged (a screening rule – the pharmacist
  confirms against the product's solubility curve).
Ingredients are charged to the IP account as now (issued through the IP panel); compounding has no fee of its own.
"""
from datetime import datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import can, requires

bp = Blueprint("compound", __name__, url_prefix="/pharmacy/compounding")
doc = Blueprint("tpndoc", __name__, url_prefix="/emr/tpn")

KINDS = ["IV admixture", "TPN"]
STATUSES = ["Requested", "Verified", "Prepared", "Released", "Cancelled"]
DILUENTS = ["Sodium chloride 0.9%", "Dextrose 5%", "Water for injection", "Ringer's lactate", "Other"]
ROUTES = ["Central", "Peripheral"]
PERIPHERAL_MAX = 900
CA_PO4_MAX = 200
TPN_FIELDS = [("weight_kg", 0.5, 300, "Weight (kg)"), ("fluid_ml_kg", 10, 200, "Fluid (mL/kg/day)"),
              ("aa_g_kg", 0, 4, "Amino acids (g/kg/day)"), ("dextrose_g_kg", 0, 20, "Dextrose (g/kg/day)"),
              ("lipid_g_kg", 0, 4, "Lipid (g/kg/day)"), ("na_mmol_kg", 0, 10, "Sodium (mmol/kg/day)"),
              ("k_mmol_kg", 0, 10, "Potassium (mmol/kg/day)"), ("ca_mmol_kg", 0, 5, "Calcium (mmol/kg/day)"),
              ("mg_mmol_kg", 0, 2, "Magnesium (mmol/kg/day)"), ("po4_mmol_kg", 0, 5, "Phosphate (mmol/kg/day)"),
              ("infusion_hours", 8, 24, "Infusion time (hours)")]


def tpn_figures(o):
    """The computed TPN figures of an order row / dict (None when the weight or fluid is missing)."""
    wt, fluid = o["weight_kg"], o["fluid_ml_kg"]
    if not wt or not fluid:
        return None
    v = lambda k: (o[k] or 0) * wt
    vol = fluid * wt
    litres = vol / 1000.0
    aa, dex, lip = v("aa_g_kg"), v("dextrose_g_kg"), v("lipid_g_kg")
    na, k, ca, mg, po4 = v("na_mmol_kg"), v("k_mmol_kg"), v("ca_mmol_kg"), v("mg_mmol_kg"), v("po4_mmol_kg")
    kcal = aa * 4 + dex * 3.4 + lip * 10
    hours = o["infusion_hours"] or 24
    cations_meq = na + k + 2 * ca + 2 * mg
    osm = (dex * 5 + aa * 10 + cations_meq * 2) / litres
    ca_meq_l, po4_l = 2 * ca / litres, po4 / litres
    warnings = []
    if o["route"] == "Peripheral" and osm > PERIPHERAL_MAX:
        warnings.append(f"Osmolarity {osm:.0f} mOsm/L is above {PERIPHERAL_MAX} for a peripheral line.")
    if ca_meq_l * po4_l > CA_PO4_MAX:
        warnings.append(f"Calcium × phosphate {ca_meq_l * po4_l:.0f} is above {CA_PO4_MAX}: risk of precipitation.")
    return {"volume_ml": round(vol), "rate_ml_h": round(vol / hours, 1), "aa_g": round(aa, 1), "dextrose_g": round(dex, 1),
            "lipid_g": round(lip, 1), "kcal": round(kcal), "kcal_kg": round(kcal / wt, 1),
            "gir": round(dex * 1000 / wt / (hours * 60), 2), "osmolarity": round(osm), "ca_po4": round(ca_meq_l * po4_l),
            "warnings": warnings}


def iv_figures(o):
    """Rate (mL/h) from the final volume and the infusion time when the rate is blank."""
    if o["rate_ml_h"]:
        return {"rate_ml_h": o["rate_ml_h"]}
    if o["final_volume_ml"] and o["infusion_hours"]:
        return {"rate_ml_h": round(o["final_volume_ml"] / o["infusion_hours"], 1)}
    return {"rate_ml_h": None}


ORDER_SQL = """SELECT c.*, p.full_name AS patient_name, p.mrn, p.date_of_birth, e.encounter_no,
                      ru.full_name AS requested_by_name, vu.full_name AS verified_by_name, pu.full_name AS prepared_by_name,
                      cu.full_name AS checked_by_name, m.drug AS med_drug
               FROM cmp_orders c JOIN patients p ON p.id = c.patient_id JOIN encounters e ON e.id = c.encounter_id
               LEFT JOIN users ru ON ru.id = c.requested_by LEFT JOIN users vu ON vu.id = c.verified_by
               LEFT JOIN users pu ON pu.id = c.prepared_by LEFT JOIN users cu ON cu.id = c.checked_by
               LEFT JOIN medications m ON m.id = c.medication_id WHERE p.deleted = 0"""


def _order(db, cid):
    o = db.execute(f"{ORDER_SQL} AND c.id = ?", (cid,)).fetchone()
    if o is None:
        abort(404)
    return o


def _num(f, name, lo, hi, label, errors):
    v = (f.get(name) or "").strip()
    if not v:
        return None
    try:
        n = float(v)
    except ValueError:
        n = None
    if n is None or not lo <= n <= hi:
        errors.append(f"{label}: enter a number from {lo} to {hi}.")
        return None
    return round(n, 3)


def _current_ip(db, pid):
    from .ipd import current_admission
    return current_admission(db, pid)


@bp.route("/")
@requires("pharmacy_compounding", "view")
def index():
    db = get_db()
    status = request.args.get("status") if request.args.get("status") in STATUSES else None
    where = "c.status = ?" if status else "c.status NOT IN ('Released', 'Cancelled')"
    rows = db.execute(f"{ORDER_SQL} AND {where} ORDER BY c.id DESC LIMIT 300", (status,) if status else ()).fetchall()
    iv_meds = db.execute("""SELECT m.id, m.drug, m.dose, m.frequency, p.full_name AS patient_name, p.mrn FROM medications m
                            JOIN encounters e ON e.id = m.encounter_id JOIN admissions a ON a.encounter_id = e.id
                            JOIN patients p ON p.id = m.patient_id
                            WHERE a.status IN ('Admitted', 'Discharge advised') AND m.status = 'Active'
                              AND COALESCE(m.deleted, 0) = 0 AND upper(COALESCE(m.route, '')) LIKE '%IV%'
                              AND NOT EXISTS (SELECT 1 FROM cmp_orders c WHERE c.medication_id = m.id
                                              AND c.status NOT IN ('Released', 'Cancelled'))
                            ORDER BY m.created_at DESC LIMIT 100""").fetchall()
    return render_template("compounding/index.html", rows=[{"o": o, "tpn": tpn_figures(o) if o["kind"] == "TPN" else None,
                                                            "iv": iv_figures(o) if o["kind"] != "TPN" else None}
                                                           for o in rows],
                           status=status, statuses=STATUSES, iv_meds=iv_meds, diluents=DILUENTS)


@bp.route("/iv", methods=("POST",))
@requires("pharmacy_compounding", "create")
def iv_new():
    """An IV admixture for an inpatient's active IV medication."""
    db = get_db()
    f = request.form
    m = db.execute("SELECT * FROM medications WHERE id = ? AND status = 'Active'", (f.get("medication_id", type=int),)).fetchone()
    errors = []
    if m is None:
        errors.append("Choose the IV medication.")
    elif _current_ip(db, m["patient_id"]) is None:
        errors.append("The patient is not admitted.")
    diluent = f.get("diluent")
    if diluent not in DILUENTS:
        errors.append("Choose the diluent.")
    vol = _num(f, "final_volume_ml", 1, 5000, "Final volume (mL)", errors)
    if vol is None and not errors:
        errors.append("Enter the final volume.")
    rate = _num(f, "rate_ml_h", 0.1, 1000, "Rate (mL/h)", errors)
    hours = _num(f, "infusion_hours", 0.1, 72, "Infusion time (hours)", errors)
    bud = _num(f, "bud_hours", 1, 720, "Stability (hours)", errors)
    if bud is None and not errors:
        errors.append("Enter the stability after preparation (hours).")
    if errors:
        for msg in errors:
            flash(msg, "error")
        return redirect(url_for("compound.index"))
    cid = db.execute("""INSERT INTO cmp_orders (kind, patient_id, encounter_id, medication_id, drug_dose, diluent,
                            final_volume_ml, rate_ml_h, infusion_hours, bud_hours, note, requested_by)
                        VALUES ('IV admixture', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (m["patient_id"], m["encounter_id"], m["id"], " ".join(x for x in (m["drug"], m["dose"]) if x),
                      diluent, vol, rate, hours, bud, (f.get("note") or "").strip()[:300] or None, g.user["id"])).lastrowid
    audit("create", "cmp_order", cid)
    db.commit()
    flash("IV admixture requested.", "success")
    return redirect(url_for("compound.view", cid=cid))


@bp.route("/<int:cid>")
@requires("pharmacy_compounding", "view")
def view(cid):
    db = get_db()
    o = _order(db, cid)
    return render_template("compounding/view.html", o=o, tpn=tpn_figures(o) if o["kind"] == "TPN" else None,
                           iv=iv_figures(o) if o["kind"] != "TPN" else None)


@bp.route("/<int:cid>/step", methods=("POST",))
@requires("pharmacy_compounding", "create")
def step(cid):
    """Move the order on: verify (pharmacist), prepare (ingredient lots), release (checked by another person, label and
    beyond-use date), or cancel with a reason."""
    db = get_db()
    o = _order(db, cid)
    action = request.form.get("action")
    note = (request.form.get("note") or "").strip()[:500]
    back = redirect(url_for("compound.view", cid=cid))
    if action == "verify":
        if o["status"] != "Requested":
            flash("Only a requested order can be verified.", "error")
            return back
        if not can("pharmacy_compounding", "verify"):
            abort(403)
        tp = tpn_figures(o) if o["kind"] == "TPN" else None
        if tp and tp["warnings"] and not note:
            flash("The order has warnings: enter the pharmacist's note to verify it anyway.", "error")
            return back
        db.execute("""UPDATE cmp_orders SET status = 'Verified', verified_by = ?, verified_at = datetime('now', 'localtime'),
                      verify_note = ? WHERE id = ?""", (g.user["id"], note or None, cid))
    elif action == "prepare":
        if o["status"] != "Verified":
            flash("Verify the order before preparing it.", "error")
            return back
        if not note:
            flash("Enter the ingredients used with their lot numbers.", "error")
            return back
        db.execute("""UPDATE cmp_orders SET status = 'Prepared', prepared_by = ?, prepared_at = datetime('now', 'localtime'),
                      prep_note = ? WHERE id = ?""", (g.user["id"], note, cid))
    elif action == "release":
        if o["status"] != "Prepared":
            flash("Only a prepared order can be released.", "error")
            return back
        if not can("pharmacy_compounding", "release"):
            abort(403)
        if o["prepared_by"] == g.user["id"]:
            flash("Another pharmacist must check and release what you prepared.", "error")
            return back
        bud_h = o["bud_hours"] or 24
        expires = (datetime.now() + timedelta(hours=bud_h)).strftime("%Y-%m-%d %H:%M:00")
        db.execute("""UPDATE cmp_orders SET status = 'Released', checked_by = ?, checked_at = datetime('now', 'localtime'),
                      expires_at = ? WHERE id = ?""", (g.user["id"], expires, cid))
    elif action == "cancel":
        if o["status"] in ("Released", "Cancelled"):
            flash("This order can't be cancelled.", "error")
            return back
        if not note:
            flash("Enter the reason for cancelling.", "error")
            return back
        db.execute("UPDATE cmp_orders SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (note, cid))
    else:
        abort(400)
    audit(action, "cmp_order", cid)
    db.commit()
    flash("Compounding order updated.", "success")
    return back


@bp.route("/<int:cid>/label")
@requires("pharmacy_compounding", "view")
def label(cid):
    db = get_db()
    o = _order(db, cid)
    if o["status"] != "Released":
        flash("The label is printed once the order is released.", "error")
        return redirect(url_for("compound.view", cid=cid))
    audit("print_label", "cmp_order", cid)
    db.commit()
    return render_template("compounding/label.html", o=o, tpn=tpn_figures(o) if o["kind"] == "TPN" else None,
                           iv=iv_figures(o) if o["kind"] != "TPN" else None)


@doc.route("/admission/<int:aid>", methods=("GET", "POST"))
@requires("emr_patients", "view")
def order(aid):
    """The doctor's TPN order for an admitted patient, per kg of weight, with the computed figures and warnings."""
    from .ipd import CURRENT, get_admission
    db = get_db()
    a = get_admission(aid)
    if request.method == "POST":
        if not can("emr_patients", "consult"):
            abort(403)
        f = request.form
        errors = []
        if a["status"] not in CURRENT:
            errors.append("The patient is not admitted.")
        vals = {k: _num(f, k, lo, hi, label, errors) for k, lo, hi, label in TPN_FIELDS}
        if not errors and (not vals["weight_kg"] or not vals["fluid_ml_kg"]):
            errors.append("Enter the weight and the fluid volume.")
        route = f.get("route")
        if route not in ROUTES:
            errors.append("Choose the line: central or peripheral.")
        if errors:
            for msg in errors:
                flash(msg, "error")
            return redirect(url_for("tpndoc.order", aid=aid))
        vals["infusion_hours"] = vals["infusion_hours"] or 24
        cols = list(vals)
        cid = db.execute(f"""INSERT INTO cmp_orders (kind, patient_id, encounter_id, route, trace_elements, vitamins,
                                 bud_hours, note, requested_by, {', '.join(cols)})
                             VALUES ('TPN', ?, ?, ?, ?, ?, 24, ?, ?, {', '.join('?' * len(cols))})""",
                         (a["patient_id"], a["encounter_id"], route, 1 if f.get("trace_elements") else 0,
                          1 if f.get("vitamins") else 0, (f.get("note") or "").strip()[:300] or None, g.user["id"],
                          *vals.values())).lastrowid
        audit("create", "cmp_order", cid)
        db.commit()
        tp = tpn_figures(dict(vals, route=route))
        flash("TPN ordered: the pharmacy verifies and compounds it.", "success")
        for w in tp["warnings"]:
            flash(w, "warning")
        return redirect(url_for("tpndoc.order", aid=aid))
    rows = db.execute(f"{ORDER_SQL} AND c.kind = 'TPN' AND c.encounter_id = ? ORDER BY c.id DESC", (a["encounter_id"],)).fetchall()
    return render_template("compounding/tpn_order.html", a=a, rows=[{"o": o, "tpn": tpn_figures(o)} for o in rows],
                           fields=TPN_FIELDS, routes=ROUTES, can_write=can("emr_patients", "consult") and a["status"] in CURRENT)
