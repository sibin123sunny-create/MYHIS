"""Service Management → Laboratory: billed lab services from sample collection to authorised result,
and Front Office → Lab Reports (print). See diagnostics.py for the workflow."""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .diagnostics import (ORDER_SQL, authorise_list, ref_range, authorise_result, billed_orders, draft_result, get_order, next_no,
                          read_values, result_parts, save_values, search_clause, settings, signatures, level_name,
                          submit)
from .holds import saves_for
from .modules import require, requires

bp = Blueprint("lab", __name__, url_prefix="/lab")
LAB = "Laboratory"
PRIO = "CASE o.priority WHEN 'STAT' THEN 0 WHEN 'Urgent' THEN 1 ELSE 2 END"


def group_by_visit(rows):
    out = {}
    for r in rows:
        out.setdefault(r["encounter_id"], []).append(r)
    return list(out.values())


def samples(db, status, q=""):
    params = [status]
    where = ""
    if q:
        where = " AND (p.mrn LIKE ? OR p.full_name LIKE ? OR s.sample_no LIKE ?)"
        params += [f"%{q}%"] * 3
    rows = db.execute(f"""SELECT s.*, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, e.encounter_no,
                                 u.full_name AS collected_by_name, du.full_name AS dispatched_by_name
                          FROM lab_samples s JOIN patients p ON p.id = s.patient_id
                          LEFT JOIN encounters e ON e.id = s.encounter_id
                          LEFT JOIN users u ON u.id = s.collected_by LEFT JOIN users du ON du.id = s.dispatched_by
                          WHERE s.status = ? AND p.deleted = 0 {where} ORDER BY s.collected_at, s.id""",
                      params).fetchall()
    tests = {}
    if rows:
        for t in db.execute(f"""SELECT sample_id, service_name, priority FROM service_orders
                                WHERE sample_id IN ({','.join('?' * len(rows))}) AND status = 'Ordered' ORDER BY id""",
                            [r["id"] for r in rows]):
            tests.setdefault(t["sample_id"], []).append(t)
    return rows, tests


def move_samples(db, ids, frm, to, who_col, at_col):
    """Collected → Dispatched → Accepted, for the ticked samples still in `frm`. Returns how many moved."""
    n = 0
    for sid in ids:
        if db.execute(f"""UPDATE lab_samples SET status = ?, {who_col} = ?, {at_col} = datetime('now', 'localtime')
                          WHERE id = ? AND status = ?""", (to, g.user["id"], sid, frm)).rowcount:
            db.execute("UPDATE service_orders SET work_status = ? WHERE sample_id = ? AND status = 'Ordered'", (to, sid))
            audit(to.lower(), "lab_sample", sid)
            n += 1
    return n


def collect_orders(db, rows, user_id):
    """Create one sample per (encounter, sample type) for the given billed orders; returns [(sample id, no)].
    A re-collected order links the rejected sample it replaces. The caller commits."""
    made, groups = [], {}
    for o in rows:
        groups.setdefault((o["encounter_id"], o["sample_type"] or "Unspecified"), []).append(o)
    for (eid, stype), tests in groups.items():
        no = next_no(db, "lab_samples", "sample_no", "SMP")
        redo = [o["id"] for o in tests if o["work_note"]]
        prev = db.execute(f"""SELECT MAX(t.sample_id) FROM lab_sample_tests t JOIN lab_samples s ON s.id = t.sample_id
                              WHERE s.status = 'Rejected' AND t.order_id IN ({','.join('?' * len(redo))})""",
                          redo).fetchone()[0] if redo else None
        sid = db.execute("""INSERT INTO lab_samples (sample_no, patient_id, encounter_id, sample_type, collected_by,
                                                     recollect_of)
                            VALUES (?, ?, ?, ?, ?, ?)""",
                         (no, tests[0]["patient_id"], eid, stype, user_id, prev)).lastrowid
        for o in tests:
            db.execute("""UPDATE service_orders SET work_status = 'Collected', sample_id = ?, work_note = NULL
                          WHERE id = ?""", (sid, o["id"]))
            db.execute("INSERT OR IGNORE INTO lab_sample_tests (sample_id, order_id) VALUES (?, ?)", (sid, o["id"]))
        audit("collect", "lab_sample", sid)
        made.append((sid, no))
    return made


# ---------------- sample collection ----------------

@bp.route("/collection", methods=("GET", "POST"))
@saves_for("order", ids=lambda: request.form.getlist("order_id", type=int))
@requires("lab_collection", "view")
def collection():
    db = get_db()
    if request.method == "POST":
        require("lab_collection", "create")
        chosen = {int(x) for x in request.form.getlist("order_id") if x.isdigit()}
        rows = [o for o in billed_orders(db, LAB, " AND o.work_status IS NULL") if o["id"] in chosen]
        if not chosen:
            flash("Tick the tests whose sample is collected.", "error")
        elif len(rows) != len(chosen):
            flash("Some tests were collected or cancelled meanwhile; check the list again.", "error")
        else:
            made = collect_orders(db, rows, g.user["id"])
            db.commit()
            flash(f"Sample{'s' if len(made) > 1 else ''} {', '.join(n for _, n in made)} collected.", "success")
            return redirect(url_for("lab.collection", printed=",".join(str(s) for s, _ in made)))
    q = request.args.get("q", "").strip()
    params = []
    rows = billed_orders(db, LAB, " AND o.work_status IS NULL" + search_clause(q, params), params,
                         f"{PRIO}, o.ordered_at, o.encounter_id, o.id")
    printed = [int(x) for x in request.args.get("printed", "").split(",") if x.isdigit()]
    recent = db.execute(f"""SELECT s.*, p.full_name AS patient_name FROM lab_samples s JOIN patients p ON p.id = s.patient_id
                            WHERE s.id IN ({','.join('?' * len(printed))})""", printed).fetchall() if printed else []
    visits = group_by_visit(rows)
    # visits with a rejected sample to collect again come first
    visits.sort(key=lambda tests: not any(t["work_note"] for t in tests))
    rejected = sum(1 for r in rows if r["work_note"])
    return render_template("diag/lab_collection.html", visits=visits, q=q, recent=recent, rejected=rejected)


# Sample label sizes (width × height mm) for label printers; one label per page.
LABEL_SIZES = {"50x25": "50 × 25 mm", "38x25": "38 × 25 mm", "60x40": "60 × 40 mm"}


def label_size(db):
    r = db.execute("SELECT label_size FROM diag_settings WHERE section = 'Laboratory'").fetchone()
    return r[0] if r and r[0] in LABEL_SIZES else "50x25"


def print_labels(db, ids):
    """Sample labels: the sample number as a Code 128 barcode, patient, tests, type and collection time (audited)."""
    from .barcode import code128_svg
    if not ids:
        abort(404)
    rows = db.execute(f"""SELECT s.*, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, e.encounter_no
                          FROM lab_samples s JOIN patients p ON p.id = s.patient_id
                          LEFT JOIN encounters e ON e.id = s.encounter_id
                          WHERE s.id IN ({','.join('?' * len(ids))}) AND p.deleted = 0 ORDER BY s.id""", ids).fetchall()
    if not rows:
        abort(404)
    tests = {}
    for t in db.execute(f"""SELECT t.sample_id, o.service_code FROM lab_sample_tests t JOIN service_orders o ON o.id = t.order_id
                            WHERE t.sample_id IN ({','.join('?' * len(ids))}) ORDER BY o.id""", ids):
        tests.setdefault(t["sample_id"], []).append(t["service_code"])
    size = label_size(db)
    w, h = (int(x) for x in size.split("x"))
    copies = max(1, min(request.args.get("copies", 1, type=int), 4))
    for r in rows:
        audit("print_label", "lab_sample", r["id"])
    db.commit()
    bars = {r["id"]: code128_svg(r["sample_no"], height=max(18, h * 2 - 22), module=0.9 if w < 45 else 1.0) for r in rows}
    return render_template("diag/lab_labels.html", rows=rows, tests=tests, bars=bars, copies=copies, w=w, h=h,
                           size_name=LABEL_SIZES[size], autoprint=not request.args.get("preview"))


@bp.route("/labels")
@requires("lab_collection", "print")
def labels():
    return print_labels(get_db(), [int(x) for x in request.args.get("ids", "").split(",") if x.isdigit()][:50])


@bp.route("/sample/<int:sid>/label")
@requires("lab_collection", "print")
def sample_label(sid):
    """Reprint a sample's label (Sample Log)."""
    return print_labels(get_db(), [sid])


def _hc_sample_links(db, rows):
    """{sample id: visit / episode link} for samples collected by Home Healthcare (display only)."""
    if not rows:
        return {}
    marks = ",".join("?" * len(rows))
    return {x["sample_id"]: x for x in db.execute(
        f"""SELECT v.sample_id, v.id AS visit_id, h.id AS enrolment_id, h.episode_no
            FROM hc_visits v JOIN hc_enrolments h ON h.id = v.enrolment_id
            WHERE v.sample_id IN ({marks})""", [r["id"] for r in rows]).fetchall()}


# ---------------- dispatch and acceptance ----------------

@bp.route("/dispatch", methods=("GET", "POST"))
@requires("lab_dispatch", "view")
def dispatch():
    db = get_db()
    if request.method == "POST":
        require("lab_dispatch", "edit")
        ids = [int(x) for x in request.form.getlist("sample_id") if x.isdigit()]
        n = move_samples(db, ids, "Collected", "Dispatched", "dispatched_by", "dispatched_at")
        db.commit()
        flash(f"{n} sample{'s' if n != 1 else ''} dispatched to the laboratory." if n else "Tick the samples to dispatch.",
              "success" if n else "error")
        return redirect(url_for("lab.dispatch"))
    q = request.args.get("q", "").strip()
    rows, tests = samples(db, "Collected", q)
    return render_template("diag/lab_samples.html", rows=rows, tests=tests, q=q, stage="dispatch",
                           hc_links=_hc_sample_links(db, rows))


@bp.route("/acceptance", methods=("GET", "POST"))
@requires("lab_acceptance", "view")
def acceptance():
    db = get_db()
    if request.method == "POST":
        require("lab_acceptance", "edit")
        ids = [int(x) for x in request.form.getlist("sample_id") if x.isdigit()]
        n = move_samples(db, ids, "Dispatched", "Accepted", "accepted_by", "accepted_at")
        db.commit()
        flash(f"{n} sample{'s' if n != 1 else ''} accepted: the tests are ready for result entry." if n
              else "Tick the samples to accept.", "success" if n else "error")
        return redirect(url_for("lab.acceptance"))
    q = request.args.get("q", "").strip()
    rows, tests = samples(db, "Dispatched", q)
    from .fields import lookups
    return render_template("diag/lab_samples.html", rows=rows, tests=tests, q=q, stage="acceptance",
                           reject_reasons=lookups()["sample_reject_reason"], hc_links=_hc_sample_links(db, rows))


def read_reject_reason(f):
    """(code, text, error) from the reject form: a reason from the list, plus an optional detail."""
    from .fields import lookups
    code = f.get("reason_code", "")
    detail = " ".join(f.get("reason", "").split())[:200]
    if code not in lookups()["sample_reject_reason"]:
        return None, None, "Choose why the sample is rejected."
    if code == "Other" and not detail:
        return None, None, "Describe the problem with the sample (reason: Other)."
    return code, f"{code} – {detail}" if detail else code, None


def reject_sample(db, s, code, text, stage):
    """The tests of sample s go back to Sample Collection; draft results entered on it are cleared."""
    db.execute("""UPDATE lab_samples SET status = 'Rejected', rejected_by = ?, rejected_at = datetime('now', 'localtime'),
                  reject_reason = ?, reject_code = ?, rejected_stage = ? WHERE id = ?""",
               (g.user["id"], text, code, stage, s["id"]))
    drafts = [r[0] for r in db.execute("""SELECT r.id FROM diag_results r JOIN service_orders o ON o.id = r.order_id
                                          WHERE o.sample_id = ? AND r.status = 'Draft'""", (s["id"],))]
    for rid in drafts:  # values measured on the rejected sample must not be reused
        db.execute("DELETE FROM diag_result_values WHERE result_id = ?", (rid,))
        db.execute("UPDATE diag_results SET findings = NULL, comment = NULL WHERE id = ?", (rid,))
    db.execute("""UPDATE service_orders SET work_status = NULL, sample_id = NULL, work_note = ?
                  WHERE sample_id = ? AND status = 'Ordered'""",
               (f"Sample {s['sample_no']} rejected: {text}. Collect again.", s["id"]))
    audit("reject", "lab_sample", s["id"])


@bp.route("/sample/<int:sid>/reject", methods=("POST",))
@requires("lab_acceptance", "edit")
def reject(sid):
    db = get_db()
    s = db.execute("SELECT * FROM lab_samples WHERE id = ?", (sid,)).fetchone()
    if s is None:
        abort(404)
    code, text, error = read_reject_reason(request.form)
    if s["status"] != "Dispatched":
        flash(f"Sample {s['sample_no']} is not waiting for acceptance.", "error")
    elif error:
        flash(error, "error")
    else:
        reject_sample(db, s, code, text, "Acceptance")
        db.commit()
        flash(f"Sample {s['sample_no']} rejected: its tests are back in Sample Collection.", "success")
    return redirect(url_for("lab.acceptance"))


def accepted_sample_rejectable(db, s):
    """An accepted sample can be rejected while none of its tests has a submitted result. Returns why not, or None."""
    if s is None or s["status"] != "Accepted":
        return "Only an accepted sample can be rejected here."
    busy = db.execute("""SELECT o.service_name FROM service_orders o JOIN diag_results r ON r.order_id = o.id
                         WHERE o.sample_id = ? AND r.status != 'Draft'""", (s["id"],)).fetchone()
    if busy:
        return f"{busy['service_name']} on this sample is already submitted: return it for correction first."
    return None


@bp.route("/result/<int:oid>/reject-sample", methods=("POST",))
@requires("lab_results", "create")
def reject_accepted(oid):
    """Found at result entry (clotted, haemolysed…): reject the accepted sample; its tests are collected again."""
    db = get_db()
    o = get_order(db, oid, LAB)
    s = db.execute("SELECT * FROM lab_samples WHERE id = ?", (o["sample_id"],)).fetchone() if o["sample_id"] else None
    code, text, error = read_reject_reason(request.form)
    why = accepted_sample_rejectable(db, s)
    if why or error:
        flash(why or error, "error")
        return redirect(url_for("lab.entry", oid=oid))
    reject_sample(db, s, code, text, "Result entry")
    db.commit()
    flash(f"Sample {s['sample_no']} rejected: its tests are back in Sample Collection.", "success")
    return redirect(url_for("lab.results"))


# ---------------- sample log ----------------

SAMPLE_SQL = """SELECT s.*, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, e.encounter_no,
                       cu.full_name AS collected_by_name, du.full_name AS dispatched_by_name,
                       au.full_name AS accepted_by_name, ru.full_name AS rejected_by_name,
                       prev.sample_no AS recollect_of_no,
                       (SELECT n.id FROM lab_samples n WHERE n.recollect_of = s.id ORDER BY n.id LIMIT 1) AS recollected_id,
                       (SELECT n.sample_no FROM lab_samples n WHERE n.recollect_of = s.id ORDER BY n.id LIMIT 1) AS recollected_no,
                       (SELECT n.collected_at FROM lab_samples n WHERE n.recollect_of = s.id ORDER BY n.id LIMIT 1) AS recollected_at
                FROM lab_samples s JOIN patients p ON p.id = s.patient_id
                LEFT JOIN encounters e ON e.id = s.encounter_id
                LEFT JOIN users cu ON cu.id = s.collected_by LEFT JOIN users du ON du.id = s.dispatched_by
                LEFT JOIN users au ON au.id = s.accepted_by LEFT JOIN users ru ON ru.id = s.rejected_by
                LEFT JOIN lab_samples prev ON prev.id = s.recollect_of"""
LOG_STATUSES = ["Collected", "Dispatched", "Accepted", "Rejected", "Recollected", "Awaiting recollection"]


def sample_tests(db, ids):
    """{sample_id: [tests]} with each test's present progress, from the sample history."""
    out = {}
    if ids:
        for t in db.execute(f"""SELECT t.sample_id, o.id, o.order_no, o.service_name, o.service_code, o.priority, o.status,
                                       o.work_status, o.sample_id AS current_sample_id, r.status AS result_status
                                FROM lab_sample_tests t JOIN service_orders o ON o.id = t.order_id
                                LEFT JOIN diag_results r ON r.order_id = o.id
                                WHERE t.sample_id IN ({','.join('?' * len(ids))}) ORDER BY o.id""", list(ids)):
            out.setdefault(t["sample_id"], []).append(t)
    return out


@bp.route("/samples")
@requires("lab_samplelog", "view")
def sample_log():
    db = get_db()
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "")
    today = date.today().isoformat()
    dfrom = request.args.get("from", today) if not q else request.args.get("from", "")
    dto = request.args.get("to", today) if not q else request.args.get("to", "")
    where, params = ["p.deleted = 0"], []
    if q:
        where.append("(s.sample_no LIKE ? OR p.mrn LIKE ? OR p.full_name LIKE ? OR e.encounter_no LIKE ?)")
        params += [f"%{q}%"] * 4
    if dfrom:
        where.append("date(s.collected_at) >= ?"); params.append(dfrom)
    if dto:
        where.append("date(s.collected_at) <= ?"); params.append(dto)
    if status == "Recollected":
        where.append("s.recollect_of IS NOT NULL")
    elif status == "Awaiting recollection":
        where.append("s.status = 'Rejected' AND NOT EXISTS (SELECT 1 FROM lab_samples n WHERE n.recollect_of = s.id)")
    elif status in LOG_STATUSES:
        where.append("s.status = ?"); params.append(status)
    if q:  # a scanned label: straight to the sample
        hit = db.execute("SELECT id FROM lab_samples WHERE sample_no = ? COLLATE NOCASE", (q,)).fetchone()
        if hit:
            return redirect(url_for("lab.sample_view", sid=hit[0]))
    rows = db.execute(f"{SAMPLE_SQL} WHERE {' AND '.join(where)} ORDER BY s.collected_at DESC, s.id DESC LIMIT 500",
                      params).fetchall()
    return render_template("diag/lab_sample_log.html", rows=rows, tests=sample_tests(db, [r["id"] for r in rows]),
                           q=q, status=status, dfrom=dfrom, dto=dto, statuses=LOG_STATUSES)


@bp.route("/samples/<int:sid>")
@requires("lab_samplelog", "view")
def sample_view(sid):
    db = get_db()
    s = db.execute(f"{SAMPLE_SQL} WHERE s.id = ?", (sid,)).fetchone()
    if s is None:
        abort(404)
    # the whole chain: the first sample and every recollection after it
    first = s
    while first["recollect_of"]:
        first = db.execute(f"{SAMPLE_SQL} WHERE s.id = ?", (first["recollect_of"],)).fetchone()
    chain, cur = [], first
    while cur is not None and len(chain) < 50:
        chain.append(cur)
        cur = db.execute(f"{SAMPLE_SQL} WHERE s.id = ?", (cur["recollected_id"],)).fetchone() if cur["recollected_id"] else None
    return render_template("diag/lab_sample_view.html", s=s, chain=chain,
                           tests=sample_tests(db, [c["id"] for c in chain]))


# ---------------- result entry ----------------

@bp.route("/results")
@requires("lab_results", "view")
def results():
    db = get_db()
    show = request.args.get("show", "todo")
    q = request.args.get("q", "").strip()
    params = []
    where = search_clause(q, params)
    status = {"todo": "'Accepted'", "pending": "'Resulted'", "done": "'Authorised'"}.get(show, "'Accepted'")
    order = f"{PRIO}, o.ordered_at" if show != "done" else "r.authorised_at DESC"
    if show == "done":
        where += " AND date(r.authorised_at) = ?"
        params.append(request.args.get("date", date.today().isoformat()))
    rows = billed_orders(db, LAB, f" AND o.work_status = {status}" + where, params, order)
    counts = {k: db.execute(f"SELECT COUNT(*) FROM ({ORDER_SQL}) x WHERE x.section = ? AND x.work_status = ?",
                            (LAB, v)).fetchone()[0] for k, v in (("todo", "Accepted"), ("pending", "Resulted"))}
    return render_template("diag/lab_results.html", rows=rows, show=show, q=q, counts=counts,
                           day=request.args.get("date", date.today().isoformat()), st=settings(db, LAB))


@bp.route("/result/<int:oid>", methods=("GET", "POST"))
@saves_for("order")
@requires("lab_results", "view")
def entry(oid):
    db = get_db()
    o = get_order(db, oid, LAB)
    if o["work_status"] not in ("Accepted", "Resulted", "Authorised"):
        flash("The sample of this test has not been accepted yet.", "error")
        return redirect(url_for("lab.results"))
    params = db.execute("SELECT * FROM lab_parameters WHERE service_id = ? AND active = 1 ORDER BY sort_order, id",
                        (o["service_id"],)).fetchall()
    r = db.execute("SELECT * FROM diag_results WHERE order_id = ?", (oid,)).fetchone()
    editable = o["work_status"] == "Accepted"
    if request.method == "POST":
        require("lab_results", "create")
        if db.execute("SELECT 1 FROM path_cases WHERE order_id = ?", (oid,)).fetchone():
            flash("This specimen is reported in Histopathology & Cytology.", "error")
            return redirect(request.url)
        if db.execute("SELECT 1 FROM micro_cases WHERE order_id = ?", (oid,)).fetchone():
            flash("This specimen is reported in Microbiology.", "error")
            return redirect(request.url)
        if not editable:
            flash("This result is already submitted.", "error")
            return redirect(request.url)
        pairs, errors = read_values(params, request.form)
        findings = request.form.get("findings", "").strip()[:8000] or None
        comment = request.form.get("comment", "").strip()[:1000] or None
        final = request.form.get("action") == "submit"
        if final and not findings and not any(v for _, v in pairs):
            errors.append("Enter the result values (or the report) before submitting.")
        if errors:
            for m in errors:
                flash(m, "error")
            return render_page(o, params, r, editable, {p["id"]: v for p, v in pairs} | dict(findings=findings, comment=comment))
        r = draft_result(db, o)
        save_values(db, r["id"], pairs)
        db.execute("UPDATE diag_results SET findings = ?, comment = ?, entered_by = ?, entered_at = datetime('now', 'localtime') "
                   "WHERE id = ?", (findings, comment, g.user["id"], r["id"]))
        if final:
            submit(db, r, o)
        audit("update", "diag_result", r["id"])
        db.commit()
        flash(f"{o['service_name']} for {o['patient_name']}: " + ("submitted for authorisation." if final else "draft saved."),
              "success")
        return redirect(url_for("lab.results") if final else request.url)
    return render_page(o, params, r, editable, None)


def render_page(o, params, r, editable, posted):
    from .fields import lookups
    db = get_db()
    values, files, trail = result_parts(db, r) if r else ([], [], [])
    current = {v["parameter_id"]: v["value"] for v in values}
    if posted is not None:
        current = posted
    hist = {}
    for v in db.execute("""SELECT x.parameter_id, x.value, x.flag, r.authorised_at FROM diag_result_values x
                           JOIN diag_results r ON r.id = x.result_id JOIN service_orders o ON o.id = r.order_id
                           WHERE o.patient_id = ? AND o.service_id = ? AND r.status = 'Authorised' AND o.id != ?
                           ORDER BY r.authorised_at DESC""", (o["patient_id"], o["service_id"], o["id"])):
        hist.setdefault(v["parameter_id"], v)  # the previous authorised value
    return render_template("diag/lab_entry.html", o=o, params=params, r=r, editable=editable, current=current,
                           posted=posted, trail=trail, hist=hist, ref_range=ref_range,
                           sig=signatures(trail, r) if r else {}, st=settings(db, LAB), level_name=level_name,
                           reject_reasons=lookups()["sample_reject_reason"], sample_tests=same_sample_tests(db, o),
                           can_reject=editable and o["sample_id"] and not accepted_sample_rejectable(
                               db, db.execute("SELECT * FROM lab_samples WHERE id = ?", (o["sample_id"],)).fetchone()))


def same_sample_tests(db, o):
    """Names of the tests in the same sample (a rejection sends all of them back)."""
    if not o["sample_id"]:
        return []
    return [r[0] for r in db.execute("SELECT service_name FROM service_orders WHERE sample_id = ? AND status = 'Ordered' "
                                     "ORDER BY id", (o["sample_id"],))]


# ---------------- authorisation ----------------

@bp.route("/authorise")
@requires("lab_authorise", "view")
def authorise():
    return authorise_list(LAB)


@bp.route("/authorise/<int:rid>", methods=("GET", "POST"), endpoint="authorise_result")
@saves_for("result")
@requires("lab_authorise", "view")
def authorise_result_view(rid):
    return authorise_result(LAB, rid)


# ---------------- Front Office → Lab Reports ----------------

@bp.route("/reports")
@requires("lab_reports", "view")
def reports():
    """Visits with authorised lab results, to print for the patient."""
    db = get_db()
    q = request.args.get("q", "").strip()
    params = [LAB]
    where = ""
    if q:
        where = " AND (p.mrn LIKE ? OR p.full_name LIKE ? OR e.encounter_no LIKE ? OR p.phone LIKE ?)"
        params += [f"%{q}%"] * 4
    else:
        where = " AND date(e.encounter_at) >= date(?, '-30 days')"
        params.append(request.args.get("date", date.today().isoformat()))
    rows = db.execute(f"""SELECT e.id AS encounter_id, e.encounter_no, e.encounter_at, p.full_name AS patient_name, p.mrn,
                                 p.gender, p.date_of_birth, p.phone, d.full_name AS doctor_name,
                                 SUM(o.work_status = 'Authorised') AS ready, COUNT(o.id) AS total,
                                 MAX(r.authorised_at) AS last_at
                          FROM service_orders o JOIN services v ON v.id = o.service_id
                          JOIN service_categories c ON c.id = v.category_id
                          JOIN encounters e ON e.id = o.encounter_id JOIN patients p ON p.id = o.patient_id
                          JOIN doctors d ON d.id = e.doctor_id JOIN bills b ON b.id = o.bill_id
                          LEFT JOIN diag_results r ON r.order_id = o.id
                          WHERE c.section = ? AND o.status = 'Ordered' AND b.status != 'Cancelled' AND p.deleted = 0 {where}
                          GROUP BY e.id, p.id, d.id HAVING SUM(o.work_status = 'Authorised') > 0 ORDER BY last_at DESC LIMIT 200""", params).fetchall()
    return render_template("diag/lab_reports.html", rows=rows, q=q)


@bp.route("/reports/<int:eid>/print")
@requires("lab_reports", "print")
def report_print(eid):
    db = get_db()
    only = [int(x) for x in request.args.get("rid", "").split(",") if x.isdigit()]
    rows = billed_orders(db, LAB, " AND o.encounter_id = ? AND r.status = 'Authorised'", [eid], "o.category_name, o.id")
    if only:
        rows = [o for o in rows if o["result_id"] in only]
    if not rows:
        abort(404)
    parts = []
    for o in rows:
        r = db.execute("SELECT * FROM diag_results WHERE id = ?", (o["result_id"],)).fetchone()
        values, files, trail = result_parts(db, r)
        parts.append({"o": o, "r": r, "values": values, "sig": signatures(trail, r)})
    for o in rows:
        audit("print", "diag_result", o["result_id"])
    db.commit()
    return render_template("diag/lab_print.html", parts=parts, o=rows[0], st=settings(db, LAB), level_name=level_name)


from . import lab_rejections  # noqa: E402,F401  (Rejection statistics: routes on this blueprint)
