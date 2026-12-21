"""Reports & BI (blueprint `reports`, /reports): hospital-wide KPIs and operational / financial analytics.

Menus (all view / print, granted by hand in User Management):
- `bi_overview`: Executive Summary across OP / ER / IP, occupancy, ALOS, ER wait times, revenue, claims, OT and IVF
- `bi_occupancy`: Bed Occupancy & ALOS (patient-days vs available bed-days, station / category breakdown, 30-day
  readmissions, in-hospital mortality, daily / monthly trend)
- `bi_er`: ER Waiting Times (time to triage, wait to doctor against triage targets, total ER stay, dispositions)
- `bi_revenue`: Revenue & Collections (billed by type / payer / insurer / department, cash & refunds by payment mode,
  insurance claim totals)
- `bi_ivf`: IVF Outcomes (cycles by type and female age band, transfers, beta hCG+, clinical pregnancy, donor use,
  embryo outcomes)
"""
import csv
import io
from datetime import date, datetime, timedelta

from flask import Blueprint, Response, render_template, request

from .db import audit, get_db
from .security import csv_writer as safe_csv_writer
from .modules import requires

bp = Blueprint("reports", __name__, url_prefix="/reports")


def _period(args):
    today = date.today()
    try:
        dfrom = date.fromisoformat(args.get("from") or "")
    except ValueError:
        dfrom = today.replace(day=1)
    try:
        dto = date.fromisoformat(args.get("to") or "")
    except ValueError:
        dto = today
    if dto < dfrom:
        dfrom, dto = dto, dfrom
    return dfrom, dto


def _parse_dt(text):
    if not text:
        return None
    s = text.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s[:19], fmt)
        except ValueError:
            pass
    try:
        return datetime.combine(date.fromisoformat(s[:10]), datetime.min.time())
    except ValueError:
        return None


def _pct(num, den):
    return round(num / den * 100, 1) if den else 0.0


def _avg(vals):
    return round(sum(vals) / len(vals), 1) if vals else 0.0


def _median(vals):
    if not vals:
        return 0.0
    s = sorted(vals)
    n = len(s)
    mid = n // 2
    return round(s[mid] if n % 2 else (s[mid - 1] + s[mid]) / 2, 1)


def _csv_response(filename, header, rows):
    buf = io.StringIO()
    w = safe_csv_writer(buf)
    w.writerow(header)
    w.writerows(rows)
    return Response(buf.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename={filename}",
                             "X-Content-Type-Options": "nosniff"})


# ---------------- 1. Occupancy, ALOS, Readmission & Mortality ----------------

def occupancy_metrics(db, dfrom, dto):
    from .ipd import loc_join
    days = (dto - dfrom).days + 1
    w_start = datetime.combine(dfrom, datetime.min.time())
    w_end = min(datetime.combine(dto + timedelta(days=1), datetime.min.time()), datetime.now())
    if w_end < w_start:
        w_end = w_start
    end_iso = (dto + timedelta(days=1)).isoformat() + " 00:00:00"
    start_iso = dfrom.isoformat() + " 00:00:00"

    # Active beds by station and by category
    beds = db.execute(f"""SELECT b.id, b.category_id, c.name AS category, s.id AS station_id, s.name AS station
                          FROM ip_beds b JOIN ip_bed_categories c ON c.id = b.category_id {loc_join()}
                          WHERE b.active = 1""").fetchall()
    by_station = {}
    by_cat = {}
    for b in beds:
        st = by_station.setdefault(b["station_id"], {"name": b["station"], "beds": 0, "patient_days": 0.0})
        st["beds"] += 1
        cat = by_cat.setdefault(b["category_id"], {"name": b["category"], "beds": 0, "patient_days": 0.0})
        cat["beds"] += 1

    stays = db.execute(f"""SELECT st.admission_id, st.from_at, st.to_at, b.category_id, s.id AS station_id
                           FROM bed_stays st JOIN ip_beds b ON b.id = st.bed_id {loc_join()}
                           JOIN admissions a ON a.id = st.admission_id
                           WHERE a.status != 'Cancelled' AND COALESCE(st.transfer_type, '') NOT IN ('Held', 'Temporary')
                             AND st.from_at < ? AND (st.to_at IS NULL OR st.to_at >= ?)""",
                       (end_iso, start_iso)).fetchall()
    parsed_stays = []
    for r in stays:
        f_dt = _parse_dt(r["from_at"])
        t_dt = _parse_dt(r["to_at"]) or w_end
        if f_dt is None:
            continue
        ov_start = max(f_dt, w_start)
        ov_end = min(t_dt, w_end)
        if ov_end <= ov_start:
            continue
        pdays = (ov_end - ov_start).total_seconds() / 86400.0
        if r["station_id"] in by_station:
            by_station[r["station_id"]]["patient_days"] += pdays
        if r["category_id"] in by_cat:
            by_cat[r["category_id"]]["patient_days"] += pdays
        parsed_stays.append((ov_start, ov_end))

    total_beds = sum(x["beds"] for x in by_station.values())
    total_avail = total_beds * days
    total_pdays = round(sum(x["patient_days"] for x in by_station.values()), 2)
    for group in (by_station, by_cat):
        for x in group.values():
            x["avail_days"] = x["beds"] * days
            x["patient_days"] = round(x["patient_days"], 2)
            x["occupancy"] = _pct(x["patient_days"], x["avail_days"])

    # Discharges, ALOS, Mortality, 30-day readmissions
    discharges = db.execute("""SELECT a.id, a.patient_id, a.admitted_at, a.discharged_at, a.discharge_type
                             FROM admissions a JOIN patients p ON p.id = a.patient_id
                             WHERE p.deleted = 0 AND a.status = 'Discharged'
                               AND date(a.discharged_at) BETWEEN ? AND ?""",
                            (dfrom.isoformat(), dto.isoformat())).fetchall()
    los_vals = []
    deaths = 0
    readmissions = 0
    for d in discharges:
        a_dt, d_dt = _parse_dt(d["admitted_at"]), _parse_dt(d["discharged_at"])
        if a_dt and d_dt and d_dt >= a_dt:
            los_vals.append((d_dt - a_dt).total_seconds() / 86400.0)
        if d["discharge_type"] == "Death":
            deaths += 1
        has_readm = db.execute(
            """SELECT 1 FROM admissions x WHERE x.patient_id = ? AND x.id != ? AND x.status != 'Cancelled'
                 AND x.admitted_at > ? AND julianday(x.admitted_at) - julianday(?) <= 30 LIMIT 1""",
            (d["patient_id"], d["id"], d["discharged_at"], d["discharged_at"])).fetchone()
        if has_readm:
            readmissions += 1

    # Trend (daily up to 62 days, monthly beyond)
    trend = []
    if days <= 62:
        cur = dfrom
        while cur <= dto:
            ds = datetime.combine(cur, datetime.min.time())
            de = min(ds + timedelta(days=1), datetime.now())
            day_pdays = 0.0
            if de > ds:
                for s0, s1 in parsed_stays:
                    o0, o1 = max(s0, ds), min(s1, de)
                    if o1 > o0:
                        day_pdays += (o1 - o0).total_seconds() / 86400.0
            trend.append({"label": cur.isoformat(), "patient_days": round(day_pdays, 2),
                          "occupancy": _pct(day_pdays, total_beds)})
            cur += timedelta(days=1)
    else:
        buckets = {}
        cur = dfrom
        while cur <= dto:
            mkey = cur.isoformat()[:7]
            b = buckets.setdefault(mkey, {"label": mkey, "days": 0, "patient_days": 0.0})
            b["days"] += 1
            ds = datetime.combine(cur, datetime.min.time())
            de = min(ds + timedelta(days=1), datetime.now())
            if de > ds:
                for s0, s1 in parsed_stays:
                    o0, o1 = max(s0, ds), min(s1, de)
                    if o1 > o0:
                        b["patient_days"] += (o1 - o0).total_seconds() / 86400.0
            cur += timedelta(days=1)
        for b in buckets.values():
            b["patient_days"] = round(b["patient_days"], 2)
            b["occupancy"] = _pct(b["patient_days"], total_beds * b["days"])
            trend.append(b)

    admitted_count = db.execute(
        """SELECT COUNT(*) FROM admissions a JOIN patients p ON p.id = a.patient_id
           WHERE p.deleted = 0 AND a.status != 'Cancelled' AND date(a.admitted_at) BETWEEN ? AND ?""",
        (dfrom.isoformat(), dto.isoformat())).fetchone()[0]

    return {
        "days": days, "beds": total_beds, "avail_days": total_avail, "patient_days": total_pdays,
        "occupancy": _pct(total_pdays, total_avail), "admitted": admitted_count, "discharged": len(discharges),
        "alos": round(sum(los_vals) / len(los_vals), 2) if los_vals else 0.0,
        "deaths": deaths, "mortality_rate": _pct(deaths, len(discharges)),
        "readmissions": readmissions, "readmission_rate": _pct(readmissions, len(discharges)),
        "stations": sorted(by_station.values(), key=lambda x: (-x["occupancy"], x["name"])),
        "categories": sorted(by_cat.values(), key=lambda x: (-x["occupancy"], x["name"])),
        "trend": trend,
    }


# ---------------- 2. ER Waiting Times ----------------

def er_metrics(db, dfrom, dto):
    from .er import WAIT_WARN_MIN
    from .nursing import TRIAGE_LEVELS
    rows = db.execute(
        """SELECT e.id, e.encounter_at, e.emr_completed_at, e.closed_at, e.er_disposition,
                  e.er_disposition_at, e.er_trauma, e.er_mlc,
                  (SELECT v.triage_level FROM vitals v WHERE v.encounter_id = e.id AND v.deleted = 0
                     AND v.triage_level IS NOT NULL ORDER BY v.recorded_at, v.id LIMIT 1) AS triage,
                  (SELECT MIN(v.recorded_at) FROM vitals v WHERE v.encounter_id = e.id AND v.deleted = 0) AS first_vital
           FROM encounters e JOIN patients p ON p.id = e.patient_id
           WHERE p.deleted = 0 AND e.encounter_type = 'ER' AND e.status != 'Cancelled'
             AND date(e.encounter_at) BETWEEN ? AND ?""",
        (dfrom.isoformat(), dto.isoformat())).fetchall()

    triage_waits, doc_waits, los_vals = [], [], []
    within_target = targeted = 0
    by_level = {lvl: {"level": lvl, "label": f"Level {lvl} ({TRIAGE_LEVELS[lvl].split(' ', 1)[0]})",
                      "target": WAIT_WARN_MIN[lvl], "visits": 0, "doc_waits": [], "within": 0}
                for lvl in TRIAGE_LEVELS}
    by_level[0] = {"level": 0, "label": "Not triaged", "target": None, "visits": 0, "doc_waits": [], "within": 0}
    dispositions = {}
    trauma = mlc = admitted = 0

    for r in rows:
        arr = _parse_dt(r["encounter_at"])
        lvl = r["triage"] if r["triage"] in TRIAGE_LEVELS else 0
        g_ = by_level[lvl]
        g_["visits"] += 1
        if r["first_vital"] and arr:
            fv = _parse_dt(r["first_vital"])
            if fv and fv >= arr:
                triage_waits.append((fv - arr).total_seconds() / 60.0)
        doc_dt = _parse_dt(r["emr_completed_at"] or r["er_disposition_at"])
        if doc_dt and arr and doc_dt >= arr:
            w = (doc_dt - arr).total_seconds() / 60.0
            doc_waits.append(w)
            g_["doc_waits"].append(w)
            if lvl in WAIT_WARN_MIN:
                targeted += 1
                if w <= WAIT_WARN_MIN[lvl]:
                    within_target += 1
                    g_["within"] += 1
        end_dt = _parse_dt(r["er_disposition_at"] or r["closed_at"])
        if end_dt and arr and end_dt >= arr:
            los_vals.append((end_dt - arr).total_seconds() / 60.0)
        disp = r["er_disposition"] or "Open / in ER"
        dispositions[disp] = dispositions.get(disp, 0) + 1
        if r["er_disposition"] == "Admitted":
            admitted += 1
        if r["er_trauma"]:
            trauma += 1
        if r["er_mlc"]:
            mlc += 1

    levels = []
    for k in (1, 2, 3, 4, 5, 0):
        g_ = by_level[k]
        levels.append({
            "level": g_["level"], "label": g_["label"], "target": g_["target"], "visits": g_["visits"],
            "avg_wait": _avg(g_["doc_waits"]), "median_wait": _median(g_["doc_waits"]),
            "within_pct": _pct(g_["within"], len(g_["doc_waits"])) if g_["target"] is not None else None,
        })

    code_blues = db.execute(
        """SELECT COUNT(*) FROM er_code_blue c JOIN encounters e ON e.id = c.encounter_id
           WHERE date(c.called_at) BETWEEN ? AND ?""",
        (dfrom.isoformat(), dto.isoformat())).fetchone()[0]

    return {
        "visits": len(rows), "triaged": len(rows) - by_level[0]["visits"],
        "avg_triage_wait": _avg(triage_waits), "avg_doc_wait": _avg(doc_waits),
        "median_doc_wait": _median(doc_waits), "avg_los": _avg(los_vals),
        "within_target_pct": _pct(within_target, targeted),
        "admitted": admitted, "admission_rate": _pct(admitted, len(rows)),
        "trauma": trauma, "mlc": mlc, "code_blues": code_blues,
        "levels": levels,
        "dispositions": sorted([{"name": k, "count": v, "pct": _pct(v, len(rows))} for k, v in dispositions.items()],
                               key=lambda x: -x["count"]),
    }


# ---------------- 3. Revenue & Collections ----------------

def revenue_metrics(db, dfrom, dto):
    frm_s, to_s = dfrom.isoformat(), dto.isoformat()
    bills = db.execute(
        """SELECT b.id, b.bill_type, COALESCE(b.payer_type, 'Self pay') AS payer_type,
                  b.gross, b.discount, b.net, b.paid,
                  i.ins_company, dep.name AS department
           FROM bills b JOIN patients p ON p.id = b.patient_id
           LEFT JOIN patient_insurance i ON i.id = b.insurance_id
           LEFT JOIN encounters e ON e.id = b.encounter_id
           LEFT JOIN departments dep ON dep.id = e.department_id
           WHERE p.deleted = 0 AND b.status != 'Cancelled' AND date(b.bill_at) BETWEEN ? AND ?""",
        (frm_s, to_s)).fetchall()

    def bucket():
        return {"count": 0, "gross": 0.0, "discount": 0.0, "net": 0.0, "paid": 0.0, "due": 0.0}

    def add(bkt, r):
        bkt["count"] += 1
        bkt["gross"] += r["gross"]
        bkt["discount"] += r["discount"]
        bkt["net"] += r["net"]
        bkt["paid"] += r["paid"]
        bkt["due"] += max(r["net"] - r["paid"], 0.0)

    by_type, by_payer, by_insurer, by_dept = {}, {}, {}, {}
    totals = bucket()
    for r in bills:
        add(totals, r)
        add(by_type.setdefault(r["bill_type"], {"name": r["bill_type"], **bucket()}), r)
        add(by_payer.setdefault(r["payer_type"], {"name": r["payer_type"], **bucket()}), r)
        if r["payer_type"] == "Insurance":
            co = r["ins_company"] or "Unspecified"
            add(by_insurer.setdefault(co, {"name": co, **bucket()}), r)
        dept = r["department"] or ("Pharmacy / Direct" if r["bill_type"] == "Pharmacy" else "Other")
        add(by_dept.setdefault(dept, {"name": dept, **bucket()}), r)

    for grp in (by_type, by_payer, by_insurer, by_dept):
        for x in grp.values():
            for k in ("gross", "discount", "net", "paid", "due"):
                x[k] = round(x[k], 2)
    for k in ("gross", "discount", "net", "paid", "due"):
        totals[k] = round(totals[k], 2)

    # Cash flow in the period: real receipts only. Applying an advance to a bill is an internal
    # transfer (mode 'Advance'), not new cash -- the cash arrived at the deposit, so deposits and
    # refunds count from patient_advances in their real mode (mirrors cashier.totals).
    pay_rows = db.execute(
        """SELECT mode,
                  COALESCE(SUM(CASE WHEN amount > 0 THEN amount ELSE 0 END), 0) AS receipts,
                  COALESCE(SUM(CASE WHEN amount < 0 THEN -amount ELSE 0 END), 0) AS refunds,
                  COALESCE(SUM(amount), 0) AS net_cash, COUNT(*) AS txns
           FROM (SELECT py.mode AS mode, py.amount AS amount
                 FROM payments py JOIN bills b ON b.id = py.bill_id JOIN patients p ON p.id = b.patient_id
                 WHERE p.deleted = 0 AND py.mode != 'Advance' AND date(py.paid_at) BETWEEN ? AND ?
                 UNION ALL
                 SELECT a.mode, a.amount
                 FROM patient_advances a JOIN patients p ON p.id = a.patient_id
                 WHERE p.deleted = 0 AND a.status = 'Done' AND date(a.created_at) BETWEEN ? AND ?) AS flow
           GROUP BY mode ORDER BY net_cash DESC""",
        (frm_s, to_s, frm_s, to_s)).fetchall()
    cash_collected = round(sum(r["net_cash"] for r in pay_rows), 2)
    cash_receipts = round(sum(r["receipts"] for r in pay_rows), 2)
    cash_refunds = round(sum(r["refunds"] for r in pay_rows), 2)

    claims = db.execute(
        """SELECT COUNT(*) AS cnt, COALESCE(SUM(total_claimed), 0) AS claimed,
                  COALESCE(SUM(total_paid), 0) AS paid, COALESCE(SUM(total_disallowed), 0) AS disallowed
           FROM insurance_claims c JOIN patients p ON p.id = c.patient_id
           WHERE p.deleted = 0 AND c.status != 'Cancelled' AND date(c.created_at) BETWEEN ? AND ?""",
        (frm_s, to_s)).fetchone()

    sort_net = lambda d: sorted(d.values(), key=lambda x: -x["net"])
    return {
        "totals": totals, "collection_pct": _pct(totals["paid"], totals["net"]),
        "by_type": sort_net(by_type), "by_payer": sort_net(by_payer),
        "by_insurer": sort_net(by_insurer), "by_dept": sort_net(by_dept),
        "payments": [dict(r) for r in pay_rows],
        "cash_collected": cash_collected, "cash_receipts": cash_receipts, "cash_refunds": cash_refunds,
        "claims": dict(claims),
    }


# ---------------- 4. IVF Outcomes ----------------

def _age_band(dob, ref):
    if not dob:
        return "Unknown"
    try:
        b = date.fromisoformat(dob[:10])
        r = date.fromisoformat(ref[:10]) if ref else date.today()
    except ValueError:
        return "Unknown"
    years = r.year - b.year - ((r.month, r.day) < (b.month, b.day))
    if years < 30:
        return "< 30"
    if years <= 34:
        return "30–34"
    if years <= 37:
        return "35–37"
    if years <= 40:
        return "38–40"
    return "> 40"


def ivf_metrics(db, dfrom, dto):
    from .ivf_cycles import CYCLE_TYPES
    frm_s, to_s = dfrom.isoformat(), dto.isoformat()
    cycles = db.execute(
        """SELECT c.*, f.date_of_birth AS female_dob
           FROM ivf_cycles c JOIN patients f ON f.id = c.female_id
           WHERE f.deleted = 0 AND c.status != 'Cancelled'
             AND COALESCE(c.start_date, date(c.created_at)) BETWEEN ? AND ?""",
        (frm_s, to_s)).fetchall()

    def init_grp(name):
        return {"name": name, "cycles": 0, "completed": 0, "transferred": 0, "beta_pos": 0,
                "clinical_preg": 0, "freeze_all": 0, "donor": 0}

    def add_c(g_, c):
        g_["cycles"] += 1
        if c["status"] == "Completed":
            g_["completed"] += 1
        if c["et_at"]:
            g_["transferred"] += 1
        if c["beta_result"] == "Positive":
            g_["beta_pos"] += 1
        if c["clinical_pregnancy"] == "Yes":
            g_["clinical_preg"] += 1
        if c["no_transfer_reason"]:
            g_["freeze_all"] += 1
        if c["egg_donor_id"] or c["sperm_donor_id"]:
            g_["donor"] += 1

    by_type = {t: init_grp(t) for t in CYCLE_TYPES}
    age_order = ["< 30", "30–34", "35–37", "38–40", "> 40", "Unknown"]
    by_age = {a: init_grp(a) for a in age_order}
    oocyte_counts = []
    totals = init_grp("All")

    for c in cycles:
        add_c(totals, c)
        add_c(by_type.setdefault(c["cycle_type"], init_grp(c["cycle_type"])), c)
        band = _age_band(c["female_dob"], c["start_date"] or c["created_at"])
        add_c(by_age[band], c)
        if c["oocytes"] is not None:
            oocyte_counts.append(c["oocytes"])

    def finalise(rows):
        out = []
        for x in rows:
            if x["cycles"] == 0:
                continue
            out.append({**x, "beta_pct": _pct(x["beta_pos"], x["transferred"]),
                        "preg_pct": _pct(x["clinical_preg"], x["transferred"])})
        return out

    cids = [c["id"] for c in cycles]
    emb = {"total": 0, "transferred": 0, "frozen": 0, "discarded": 0, "arrested": 0}
    if cids:
        for st, cnt in db.execute(
                f"SELECT status, COUNT(*) FROM ivf_embryos WHERE cycle_id IN ({','.join('?' * len(cids))}) GROUP BY status",
                cids):
            emb["total"] += cnt
            k = st.lower()
            if k in emb:
                emb[k] = cnt

    return {
        "totals": {**totals, "beta_pct": _pct(totals["beta_pos"], totals["transferred"]),
                   "preg_pct": _pct(totals["clinical_preg"], totals["transferred"]),
                   "avg_oocytes": _avg(oocyte_counts)},
        "by_type": finalise([by_type[t] for t in CYCLE_TYPES]),
        "by_age": finalise([by_age[a] for a in age_order]),
        "embryos": emb,
    }


# ---------------- 5. Executive Overview ----------------

def overview_metrics(db, dfrom, dto):
    frm_s, to_s = dfrom.isoformat(), dto.isoformat()
    visits = dict(db.execute(
        """SELECT e.encounter_type, COUNT(*) FROM encounters e JOIN patients p ON p.id = e.patient_id
           WHERE p.deleted = 0 AND e.status != 'Cancelled' AND date(e.encounter_at) BETWEEN ? AND ?
           GROUP BY e.encounter_type""", (frm_s, to_s)).fetchall())
    ot_done = db.execute(
        """SELECT COUNT(*) FROM ot_cases c JOIN ot_requests r ON r.id = c.request_id
           WHERE c.out_of_room_at IS NOT NULL AND date(c.in_room_at) BETWEEN ? AND ?""",
        (frm_s, to_s)).fetchone()[0]
    occ = occupancy_metrics(db, dfrom, dto)
    er = er_metrics(db, dfrom, dto)
    rev = revenue_metrics(db, dfrom, dto)
    ivf = ivf_metrics(db, dfrom, dto)
    return {"visits": visits, "ot_done": ot_done, "occ": occ, "er": er, "rev": rev, "ivf": ivf}


# ---------------- Routes ----------------

@bp.route("/")
@requires("bi_overview", "view")
def overview():
    dfrom, dto = _period(request.args)
    data = overview_metrics(get_db(), dfrom, dto)
    return render_template("reports/overview.html", frm=dfrom.isoformat(), to=dto.isoformat(), **data)


@bp.route("/print")
@requires("bi_overview", "print")
def overview_print():
    dfrom, dto = _period(request.args)
    db = get_db()
    data = overview_metrics(db, dfrom, dto)
    audit("print", "bi_overview")
    db.commit()
    return render_template("reports/overview_print.html", frm=dfrom.isoformat(), to=dto.isoformat(), **data)


@bp.route("/occupancy")
@requires("bi_occupancy", "view")
def occupancy():
    dfrom, dto = _period(request.args)
    data = occupancy_metrics(get_db(), dfrom, dto)
    if request.args.get("format") == "csv":
        return _csv_response(f"occupancy-{dfrom}-{dto}.csv",
                             ["Station", "Beds", "Available bed-days", "Occupied patient-days", "Occupancy %"],
                             [(s["name"], s["beds"], s["avail_days"], s["patient_days"], s["occupancy"])
                              for s in data["stations"]])
    return render_template("reports/occupancy.html", frm=dfrom.isoformat(), to=dto.isoformat(), **data)


@bp.route("/occupancy/print")
@requires("bi_occupancy", "print")
def occupancy_print():
    dfrom, dto = _period(request.args)
    db = get_db()
    data = occupancy_metrics(db, dfrom, dto)
    audit("print", "bi_occupancy")
    db.commit()
    return render_template("reports/occupancy_print.html", frm=dfrom.isoformat(), to=dto.isoformat(), **data)


@bp.route("/er")
@requires("bi_er", "view")
def er():
    dfrom, dto = _period(request.args)
    data = er_metrics(get_db(), dfrom, dto)
    if request.args.get("format") == "csv":
        return _csv_response(f"er-wait-{dfrom}-{dto}.csv",
                             ["Triage level", "Visits", "Target min", "Avg wait min", "Median wait min", "Within target %"],
                             [(l["label"], l["visits"], l["target"] if l["target"] is not None else "",
                               l["avg_wait"], l["median_wait"],
                               l["within_pct"] if l["within_pct"] is not None else "") for l in data["levels"]])
    return render_template("reports/er.html", frm=dfrom.isoformat(), to=dto.isoformat(), **data)


@bp.route("/er/print")
@requires("bi_er", "print")
def er_print():
    dfrom, dto = _period(request.args)
    db = get_db()
    data = er_metrics(db, dfrom, dto)
    audit("print", "bi_er")
    db.commit()
    return render_template("reports/er_print.html", frm=dfrom.isoformat(), to=dto.isoformat(), **data)


@bp.route("/revenue")
@requires("bi_revenue", "view")
def revenue():
    dfrom, dto = _period(request.args)
    data = revenue_metrics(get_db(), dfrom, dto)
    if request.args.get("format") == "csv":
        return _csv_response(f"revenue-{dfrom}-{dto}.csv",
                             ["Bill type", "Bills", "Gross", "Discount", "Net", "Paid", "Outstanding"],
                             [(r["name"], r["count"], f"{r['gross']:.2f}", f"{r['discount']:.2f}",
                               f"{r['net']:.2f}", f"{r['paid']:.2f}", f"{r['due']:.2f}") for r in data["by_type"]])
    return render_template("reports/revenue.html", frm=dfrom.isoformat(), to=dto.isoformat(), **data)


@bp.route("/revenue/print")
@requires("bi_revenue", "print")
def revenue_print():
    dfrom, dto = _period(request.args)
    db = get_db()
    data = revenue_metrics(db, dfrom, dto)
    audit("print", "bi_revenue")
    db.commit()
    return render_template("reports/revenue_print.html", frm=dfrom.isoformat(), to=dto.isoformat(), **data)


@bp.route("/ivf")
@requires("bi_ivf", "view")
def ivf():
    dfrom, dto = _period(request.args)
    data = ivf_metrics(get_db(), dfrom, dto)
    if request.args.get("format") == "csv":
        return _csv_response(f"ivf-outcomes-{dfrom}-{dto}.csv",
                             ["Cycle type", "Cycles", "Completed", "Transferred", "Positive hCG", "Clinical pregnancy", "Pregnancy %"],
                             [(r["name"], r["cycles"], r["completed"], r["transferred"], r["beta_pos"],
                               r["clinical_preg"], r["preg_pct"]) for r in data["by_type"]])
    return render_template("reports/ivf.html", frm=dfrom.isoformat(), to=dto.isoformat(), **data)


@bp.route("/ivf/print")
@requires("bi_ivf", "print")
def ivf_print():
    dfrom, dto = _period(request.args)
    db = get_db()
    data = ivf_metrics(db, dfrom, dto)
    audit("print", "bi_ivf")
    db.commit()
    return render_template("reports/ivf_print.html", frm=dfrom.isoformat(), to=dto.isoformat(), **data)
