"""Operation theatre tariff: how a surgery's charge is worked out (Master → OT Tariff, menu `ot_tariff`).

A surgery is charged in parts, from the same engine (`compute`) for the estimate at the request and the final charge
after the operation:

* Surgeon fee per procedure = the Surgery service's price (a payer's price list overrides it, `price_lists.service_price`);
  bilateral × `bilateral_pct`; several procedures in one session are ranked by fee, highest first: 100 %, the second
  × `multi_second_pct`, the rest × `multi_other_pct`.
* Assistant surgeon = `assistant_pct` of the surgeon total (when there is an assistant).
* Anaesthesia by type (`ot_anaesthesia_types`): a fixed amount or a percentage of the surgeon total; ASA III or higher
  adds `asa_high_pct`.
* OT time by theatre (`ot_theatres`): the first hour, then each started 30 minutes.
* Recovery room: `recovery_rate`.
* Room category: the bed category's `surgery_pct` on the parts in `room_applies`; emergency: `emergency_pct` on the
  parts in `emergency_applies` – each a separate line.

Every line carries its arithmetic, amounts are rounded to 2 decimals, and the values used are returned as a snapshot
(stored with the estimate / charge, so editing the tariff never changes past figures). Implants, consumables and drugs
are charged at their item prices, not here.
"""
import json
import math

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import require, requires

bp = Blueprint("ottariff", __name__, url_prefix="/master/ot-tariff")

PARTS = {"surgeon": "Surgeon", "assistant": "Assistant surgeon", "anaesthesia": "Anaesthesia", "ot": "OT time",
         "recovery": "Recovery room"}
GRADES = ["Minor", "Intermediate", "Major", "Super-major"]
SIDES = ["N/A", "Left", "Right", "Bilateral"]
DEFAULTS = {"assistant_pct": 20, "multi_second_pct": 50, "multi_other_pct": 25, "bilateral_pct": 150,
            "emergency_pct": 25, "asa_high_pct": 20, "recovery_rate": 1500,
            "room_applies": "surgeon,assistant,anaesthesia,ot", "emergency_applies": "surgeon,assistant,anaesthesia"}
SEED_THEATRES = [("OT 1", "Major", 6000, 2000), ("OT 2", "Major", 6000, 2000), ("Minor OT", "Minor", 2500, 800)]
SEED_ANAESTHESIA = [("General anaesthesia", "Percent", 40), ("Spinal / epidural", "Percent", 30),
                    ("Regional nerve block", "Percent", 25), ("Local with sedation", "Percent", 15),
                    ("Local anaesthesia", "Fixed", 0)]
ROOM_PCT = {"Semi-private Room": 10, "Private Room": 20, "ICU": 0, "General Ward": 0}


def seed(db):
    """First start: the tariff settings, theatres, anaesthesia types and room-category percentages (fill empty only)."""
    if db.execute("SELECT 1 FROM ot_tariff").fetchone() is None:
        db.execute(f"INSERT INTO ot_tariff (id, {', '.join(DEFAULTS)}) VALUES (1, {', '.join('?' * len(DEFAULTS))})",
                   list(DEFAULTS.values()))
    if db.execute("SELECT 1 FROM ot_theatres").fetchone() is None:
        db.executemany("INSERT INTO ot_theatres (name, theatre_type, first_hour_rate, extra_30_rate) VALUES (?, ?, ?, ?)",
                       SEED_THEATRES)
    if db.execute("SELECT 1 FROM ot_anaesthesia_types").fetchone() is None:
        db.executemany("INSERT INTO ot_anaesthesia_types (name, basis, value, sort_order) VALUES (?, ?, ?, ?)",
                       [(n, b, v, i) for i, (n, b, v) in enumerate(SEED_ANAESTHESIA)])


def settings(db):
    return db.execute("SELECT * FROM ot_tariff WHERE id = 1").fetchone()


def money(x):
    return round(x + 1e-9, 2)


def compute(db, procedures, anaesthesia=None, theatre=None, minutes=None, assistant=False, recovery=True,
            emergency=False, asa=None, room_category=None, price_list=None):
    """Charge lines for a surgery. `procedures`: [(service row, side)]; `anaesthesia`, `theatre`, `room_category`:
    rows or None; `price_list`: the payer's list row or None. Returns {"lines": [{part, description, amount}],
    "total", "snapshot"}."""
    from .price_lists import service_price
    t = settings(db)
    lines, snap = [], {"tariff": dict(t), "procedures": [], "price_list_id": price_list["id"] if price_list else None}
    fees = []
    for s, side in procedures:
        base, list_id = service_price(db, price_list, s)
        fee = base * (t["bilateral_pct"] / 100 if side == "Bilateral" else 1)
        fees.append((fee, base, s, side, list_id))
    fees.sort(key=lambda x: -x[0])
    surgeon = 0
    for i, (fee, base, s, side, list_id) in enumerate(fees):
        pct = 100 if i == 0 else (t["multi_second_pct"] if i == 1 else t["multi_other_pct"])
        amt = money(fee * pct / 100)
        surgeon += amt
        how = f"{base:.2f}" + (f" × {t['bilateral_pct']:g}% bilateral" if side == "Bilateral" else "") + \
              (f" × {pct:g}% ({'2nd' if i == 1 else 'further'} procedure)" if i else "")
        side_txt = f" – {side}" if side not in (None, "", "N/A") else ""
        lines.append({"part": "surgeon", "description": f"Surgeon – {s['name']} ({s['code']}){side_txt}: {how}",
                      "amount": amt, "sbs_code": s["sbs_code"]})
        snap["procedures"].append({"service_id": s["id"], "code": s["code"], "name": s["name"], "side": side,
                                   "price": base, "price_list_id": list_id, "pct": pct})
    surgeon = money(surgeon)
    parts = {"surgeon": surgeon}
    if assistant and surgeon:
        amt = money(surgeon * t["assistant_pct"] / 100)
        parts["assistant"] = amt
        lines.append({"part": "assistant", "description": f"Assistant surgeon: {t['assistant_pct']:g}% of {surgeon:.2f}",
                      "amount": amt})
    if anaesthesia is not None:
        if anaesthesia["basis"] == "Percent":
            amt = money(surgeon * anaesthesia["value"] / 100)
            how = f"{anaesthesia['value']:g}% of {surgeon:.2f}"
        else:
            amt, how = money(anaesthesia["value"]), "fixed"
        if asa and asa >= 3 and amt:
            extra = money(amt * t["asa_high_pct"] / 100)
            how += f" + {t['asa_high_pct']:g}% for ASA {asa}"
            amt = money(amt + extra)
        parts["anaesthesia"] = amt
        snap["anaesthesia"] = dict(anaesthesia)
        lines.append({"part": "anaesthesia", "description": f"Anaesthesia – {anaesthesia['name']}: {how}", "amount": amt})
    if theatre is not None and minutes:
        extra_units = max(0, math.ceil((minutes - 60) / 30))
        amt = money(theatre["first_hour_rate"] + extra_units * theatre["extra_30_rate"])
        parts["ot"] = amt
        snap["theatre"] = dict(theatre)
        lines.append({"part": "ot", "description": f"OT time – {theatre['name']}, {minutes} min: first hour "
                      f"{theatre['first_hour_rate']:.2f}" + (f" + {extra_units} × 30 min at {theatre['extra_30_rate']:.2f}"
                                                              if extra_units else ""), "amount": amt})
    if recovery and t["recovery_rate"]:
        parts["recovery"] = money(t["recovery_rate"])
        lines.append({"part": "recovery", "description": "Recovery room", "amount": parts["recovery"]})
    for key, pct, label, applies in (
            ("room", room_category["surgery_pct"] if room_category else 0,
             f"Room category {room_category['name']}" if room_category else "", t["room_applies"]),
            ("emergency", t["emergency_pct"] if emergency else 0, "Emergency / after hours", t["emergency_applies"])):
        on = [p for p in (applies or "").split(",") if p in parts and parts[p]]
        base = money(sum(parts[p] for p in on))
        if pct and base:
            lines.append({"part": key, "description": f"{label}: +{pct:g}% on {', '.join(PARTS[p].lower() for p in on)} "
                          f"({base:.2f})", "amount": money(base * pct / 100)})
    if room_category:
        snap["room_category"] = {"name": room_category["name"], "surgery_pct": room_category["surgery_pct"]}
    snap.update(minutes=minutes, assistant=bool(assistant), recovery=bool(recovery), emergency=bool(emergency), asa=asa)
    total = money(sum(x["amount"] for x in lines))
    pkg, note = package_for(db, price_list, procedures, room_category)
    if note:
        snap["package_note"] = note
    if pkg is not None:
        s, side, price, row = pkg
        side_txt = f" – {side}" if side not in (None, "", "N/A") else ""
        stay_txt = f", {row['stay_days']} stay days included" if row["stay_days"] else ""
        snap.update(package={"service_id": s["id"], "code": s["code"], "name": s["name"], "side": side, "price": price,
                             "stay_days": row["stay_days"], "room_category_id": row["room_category_id"],
                             "multi_procedures": row["multi_procedures"], "bilateral": row["bilateral"],
                             "price_list_id": price_list["id"], "price_list": price_list["name"]},
                    tariff_lines=lines, tariff_total=total)
        return {"lines": [{"part": "package", "amount": money(price), "sbs_code": s["sbs_code"],
                           "description": f"Surgery package – {s['name']} ({s['code']}){side_txt}, {price_list['name']}"
                                          f"{stay_txt}: surgeon, assistant, anaesthesia, OT time and recovery"}],
                "total": money(price), "snapshot": snap}
    return {"lines": lines, "total": total, "snapshot": snap}


def package_for(db, price_list, procedures, room_category=None):
    """((service, side, price, package row) or None, note or None): the payer's flat package when it covers these
    procedures (several only if the package says so, bilateral only if it says so); otherwise the itemised tariff,
    with the reason when a package exists but can't be used."""
    from .price_lists import surgery_package
    if price_list is None or not procedures:
        return None, None
    found = [(s, side, surgery_package(db, price_list, s["id"], room_category["id"] if room_category else None))
             for s, side in procedures]
    with_pkg = [x for x in found if x[2] is not None]
    if not with_pkg:
        return None, None
    if len(procedures) > 1:
        multi = [x for x in with_pkg if x[2]["multi_procedures"]]
        if not multi:
            return None, (f"Surgery package for {', '.join(x[0]['name'] for x in with_pkg)} not used: {len(procedures)} "
                          "procedures and the package covers one – the itemised tariff applies.")
        with_pkg = multi
    s, side, row = with_pkg[0]
    if side == "Bilateral" and not row["bilateral"]:
        return None, f"Surgery package for {s['name']} not used: bilateral – the itemised tariff applies."
    return (s, side, row["price"], row), None


def anaesthesia_types(db, active=True):
    return db.execute(f"SELECT * FROM ot_anaesthesia_types {'WHERE active = 1' if active else ''} "
                      "ORDER BY sort_order, name").fetchall()


def theatres(db, active=True):
    return db.execute(f"SELECT * FROM ot_theatres {'WHERE active = 1' if active else ''} ORDER BY name").fetchall()


def surgery_services(db, everywhere=False):
    """Operations offered at this location; `everywhere` for the tariff's own pages, which hold the group's list."""
    from .site_masters import applies, place
    here = "1 = 1" if everywhere else applies("services", "v", place(db))
    return db.execute(f"""SELECT v.*, sc.name AS subcategory FROM services v JOIN service_categories c ON c.id = v.category_id
                         LEFT JOIN service_subcategories sc ON sc.id = v.subcategory_id
                         WHERE c.name = 'Surgery' AND v.active = 1 AND {here} ORDER BY v.name""").fetchall()


# ---------------------------------------------------------------- master

def _num(f, key, lo, hi, label):
    v = finite_float((f.get(key) or "").strip()) if (f.get(key) or "").strip() else None
    if v is None or not lo <= v <= hi:
        raise RuleError(f"{label}: enter a number from {lo:g} to {hi:g}.", back=url_for("ottariff.index"))
    return round(v, 2)


@bp.route("/", methods=("GET", "POST"))
@requires("ot_tariff", "view")
def index():
    db = get_db()
    if request.method == "POST":
        require("ot_tariff", "edit")
        f = request.form
        what = f.get("what")
        if what == "settings":
            d = {k: _num(f, k, 0, 500, k.replace("_", " ")) for k in ("assistant_pct", "multi_second_pct", "multi_other_pct",
                                                                        "bilateral_pct", "emergency_pct", "asa_high_pct")}
            d["recovery_rate"] = _num(f, "recovery_rate", 0, 1e7, "Recovery room rate")
            d["room_applies"] = ",".join(p for p in PARTS if f.get(f"room_{p}"))
            d["emergency_applies"] = ",".join(p for p in PARTS if f.get(f"emergency_{p}"))
            db.execute(f"UPDATE ot_tariff SET {', '.join(k + ' = ?' for k in d)}, updated_at = datetime('now', 'localtime') "
                       "WHERE id = 1", list(d.values()))
            audit("update", "ot_tariff", 1)
            msg = "Tariff rules saved. Estimates already made keep their figures."
        elif what == "theatre":
            tid = f.get("id", type=int)
            name = " ".join(f.get("name", "").split())[:60]
            if not name:
                raise RuleError("Enter the theatre name.", back=url_for("ottariff.index"))
            if db.execute("SELECT 1 FROM ot_theatres WHERE name = ? COLLATE NOCASE AND id != ?", (name, tid or 0)).fetchone():
                raise RuleError(f"{name} is already in the list.", back=url_for("ottariff.index"))
            d = {"name": name, "theatre_type": (f.get("theatre_type") or "Major")[:30],
                 "first_hour_rate": _num(f, "first_hour_rate", 0, 1e7, "First hour"),
                 "extra_30_rate": _num(f, "extra_30_rate", 0, 1e7, "Each further 30 minutes"),
                 "active": 1 if f.get("active") else 0}
            if tid:
                db.execute(f"UPDATE ot_theatres SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), tid])
            else:
                tid = db.execute(f"INSERT INTO ot_theatres ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
            audit("save", "ot_theatre", tid)
            msg = f"Theatre {name} saved."
        elif what == "anaesthesia":
            aid = f.get("id", type=int)
            name = " ".join(f.get("name", "").split())[:60]
            basis = f.get("basis")
            if not name or basis not in ("Fixed", "Percent"):
                raise RuleError("Enter the anaesthesia type and whether it is a fixed amount or a percentage.",
                                back=url_for("ottariff.index"))
            d = {"name": name, "basis": basis,
                 "value": _num(f, "value", 0, 500 if basis == "Percent" else 1e7, "Anaesthesia charge"),
                 "consent_needed": 1 if f.get("consent_needed") else 0, "active": 1 if f.get("active") else 0}
            if aid:
                db.execute(f"UPDATE ot_anaesthesia_types SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), aid])
            else:
                aid = db.execute(f"INSERT INTO ot_anaesthesia_types ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
            audit("save", "ot_anaesthesia_type", aid)
            msg = f"Anaesthesia type {name} saved."
        elif what == "rooms":
            for c in db.execute("SELECT id FROM ip_bed_categories").fetchall():
                if f"pct_{c['id']}" in f:
                    db.execute("UPDATE ip_bed_categories SET surgery_pct = ? WHERE id = ?",
                               (_num(f, f"pct_{c['id']}", 0, 500, "Room category percentage"), c["id"]))
            audit("update", "ot_room_pct", 1)
            msg = "Room category percentages saved."
        elif what == "consent":
            kind = f.get("kind")
            t = db.execute("SELECT * FROM ot_consent_templates WHERE kind = ?", (kind,)).fetchone()
            title, body = f.get("title", "").strip()[:150], f.get("body", "").strip()[:8000]
            body_ar = f.get("body_ar", "").strip()[:8000] or None
            if t is None or not title or not body:
                raise RuleError("Enter the consent title and text.", back=url_for("ottariff.index", consent=kind) + "#consent")
            version = t["version"] + (1 if (title, body, body_ar) != (t["title"], t["body"], t["body_ar"]) else 0)
            db.execute("""UPDATE ot_consent_templates SET title = ?, body = ?, body_ar = ?, version = ?,
                          updated_at = datetime('now', 'localtime'), updated_by = ? WHERE id = ?""",
                       (title, body, body_ar, version, g.user["id"], t["id"]))
            audit("update", "ot_consent_template", t["id"])
            msg = f"Consent text saved (version {version}). Consents already prepared keep their own text."
        elif what == "procedures":
            for s in surgery_services(db, everywhere=True):
                g_ = f.get(f"grade_{s['id']}")
                if g_ is not None:
                    mins = f.get(f"min_{s['id']}", type=int)
                    db.execute("UPDATE services SET surgery_grade = ?, surgery_minutes = ? WHERE id = ?",
                               (g_ if g_ in GRADES else None, mins if mins and 5 <= mins <= 1440 else None, s["id"]))
            audit("update", "ot_procedures", 1)
            msg = "Procedure grades and durations saved (the fee is the service price in the Service Master)."
        else:
            raise RuleError("Unknown form.", back=url_for("ottariff.index"))
        db.commit()
        flash(msg, "success")
        return redirect(url_for("ottariff.index") + f"#{what}")
    return render_template("ot/tariff.html", t=settings(db), parts=PARTS, theatres=theatres(db, active=False),
                           anaesthesia=anaesthesia_types(db, active=False), grades=GRADES,
                           rooms=db.execute("SELECT * FROM ip_bed_categories ORDER BY name").fetchall(),
                           procedures=surgery_services(db, everywhere=True), edit_t=request.args.get("theatre", type=int),
                           edit_a=request.args.get("anaesthesia", type=int),
                           consents=db.execute("SELECT * FROM ot_consent_templates ORDER BY id").fetchall(),
                           edit_c=request.args.get("consent"))
