"""Service Management → Radiology and Cardiology: billed imaging / cardiology services from
acknowledgement to authorised report. One set of views, registered as two blueprints
(`radiology`, `cardiology`) so each section has its own menus and privileges.
See diagnostics.py for the workflow."""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .auth import safe_path
from .db import audit, get_db
from .diagnostics import (ORDER_SQL, SECTIONS, authorise_list, authorise_result, billed_orders, draft_result,
                          get_order, level_name, next_no, pacs_link, remove_files, result_parts, save_files,
                          search_clause, settings, signatures, submit)
from .modules import require

PRIO = "CASE o.priority WHEN 'STAT' THEN 0 WHEN 'Urgent' THEN 1 ELSE 2 END"
# worklist tab -> work_status
TABS = [("todo", "To acknowledge", None), ("ack", "Acknowledged", "Acknowledged"), ("arrived", "Arrived", "Arrived"),
        ("progress", "In progress", "In progress"), ("report", "To report", "Completed"),
        ("pending", "Awaiting authorisation", "Resulted"), ("done", "Authorised", "Authorised")]
# step -> (from status, to status, flash)
STEPS = {
    "acknowledge": (None, "Acknowledged", "acknowledged"),
    "arrive": ("Acknowledged", "Arrived", "marked arrived"),
    "start": ("Arrived", "In progress", "started"),
    "complete": ("In progress", "Completed", "completed: ready to report"),
}


def resources(db, section):
    return db.execute("SELECT * FROM diag_resources WHERE section = ? AND active = 1 ORDER BY sort_order, name",
                      (section,)).fetchall()


def make_blueprint(section):
    key = SECTIONS[section]["bp"]
    menu = SECTIONS[section]["work_menu"]
    auth_menu = SECTIONS[section]["auth_menu"]
    bp = Blueprint(key, __name__, url_prefix=f"/{key}")

    def guard(action="view", m=menu):
        require(m, action)

    @bp.route("/")
    def worklist():
        guard()
        db = get_db()
        tab = request.args.get("tab", "todo")
        tabs = {t: (label, status) for t, label, status in TABS}
        if tab not in tabs:
            tab = "todo"
        q = request.args.get("q", "").strip()
        params = []
        status = tabs[tab][1]
        where = " AND o.work_status IS NULL" if status is None else " AND o.work_status = ?"
        if status:
            params.append(status)
        day = request.args.get("date", date.today().isoformat())
        if tab == "done" and not q:
            where += " AND date(r.authorised_at) = ?"
            params.append(day)
        where += search_clause(q, params)
        rows = billed_orders(db, section, where, params,
                             "r.authorised_at DESC" if tab == "done" else f"{PRIO}, o.ordered_at, o.id")
        counts = {}
        for t, _, s in TABS[:-1]:
            counts[t] = db.execute(f"SELECT COUNT(*) FROM ({ORDER_SQL}) x WHERE x.section = ? AND " +
                                   ("x.work_status IS NULL" if s is None else "x.work_status = ?"),
                                   [section] + ([s] if s else [])).fetchone()[0]
        return render_template("diag/imaging_worklist.html", section=section, ep=key, menu=menu, rows=rows, tab=tab,
                               tabs=TABS, counts=counts, q=q, day=day, resources=resources(db, section))

    @bp.route("/order/<int:oid>/<step>", methods=("POST",))
    def step(oid, step):
        guard("edit")
        if step not in STEPS:
            abort(404)
        db = get_db()
        o = get_order(db, oid, section)
        frm, to, done = STEPS[step]
        back = redirect(safe_path(request.form.get("next"), url_for(f"{key}.worklist")))
        if o["work_status"] != frm:
            flash(f"{o['service_name']} for {o['patient_name']} is {o['work_status'] or 'not acknowledged'} now; "
                  "the list was out of date.", "error")
            return back
        rid = request.form.get("resource_id", type=int) or o["resource_id"]
        if rid and not db.execute("SELECT 1 FROM diag_resources WHERE id = ? AND section = ? AND active = 1",
                                  (rid, section)).fetchone():
            flash("Choose a valid room / resource.", "error")
            return back
        if step == "start" and not rid:
            flash("Choose the room / resource the service is done in.", "error")
            return back
        if section == "Radiology" and step in ("start", "complete"):
            from .rad_safety import complete_problem, start_problem
            problem = start_problem(db, o) if step == "start" else complete_problem(db, o)
            if problem:
                flash(problem, "error")
                return back
        sets = {"work_status": to, "resource_id": rid}
        if step == "acknowledge":
            sets.update(accession_no=o["accession_no"] or next_no(db, "service_orders", "accession_no", "ACC"),
                        acknowledged_by=g.user["id"])
        elif step == "start":
            sets.update(started_by=g.user["id"])
        elif step == "complete":
            sets.update(completed_by=g.user["id"])
        stamp = {"acknowledge": "acknowledged_at", "arrive": "arrived_at", "start": "started_at",
                 "complete": "completed_at"}[step]
        db.execute(f"UPDATE service_orders SET {', '.join(k + ' = ?' for k in sets)}, {stamp} = datetime('now', 'localtime') "
                   "WHERE id = ?", [*sets.values(), oid])
        audit(step, "service_order", oid)
        db.commit()
        flash(f"{o['service_name']} for {o['patient_name']} {done}.", "success")
        return back

    @bp.route("/report/<int:oid>", methods=("GET", "POST"))
    def report(oid):
        guard()
        db = get_db()
        o = get_order(db, oid, section)
        if o["work_status"] not in ("Completed", "Resulted", "Authorised"):
            flash("Mark the service completed before reporting.", "error")
            return redirect(url_for(f"{key}.worklist"))
        r = db.execute("SELECT * FROM diag_results WHERE order_id = ?", (oid,)).fetchone()
        editable = o["work_status"] == "Completed"
        st = settings(db, section)
        if request.method == "POST":
            guard("create")
            if not editable:
                flash("This report is already submitted.", "error")
                return redirect(request.url)
            f = request.form
            source = "PACS" if f.get("source") == "PACS" else "Manual"
            findings = f.get("findings", "").strip()[:20000] or None
            impression = f.get("impression", "").strip()[:4000] or None
            final = f.get("action") == "submit"
            r = draft_result(db, o)
            err = save_files(db, r["id"], request.files.getlist("files"))
            if err:
                flash(err, "error")
                db.rollback()
                return redirect(request.url)
            remove_files(db, r["id"], [int(x) for x in f.getlist("remove_file") if x.isdigit()])
            db.execute("""UPDATE diag_results SET source = ?, findings = ?, impression = ?, entered_by = ?,
                          entered_at = datetime('now', 'localtime') WHERE id = ?""",
                       (source, findings, impression, g.user["id"], r["id"]))
            has_report_file = db.execute("SELECT 1 FROM diag_result_files WHERE result_id = ? AND kind = 'report'",
                                         (r["id"],)).fetchone()
            if final and not (findings or impression or (source == "PACS" and has_report_file)):
                db.commit()
                flash("Enter the findings / impression (or attach the PACS report) before submitting. The draft is saved.",
                      "error")
                return redirect(request.url)
            if final:
                submit(db, r, o)
            audit("update", "diag_result", r["id"])
            db.commit()
            flash(f"{o['service_name']} for {o['patient_name']}: " +
                  ("report submitted for authorisation." if final else "draft saved."), "success")
            return redirect(url_for(f"{key}.worklist", tab="report") if final else request.url)
        values, files, trail = result_parts(db, r) if r else ([], [], [])
        return render_template("diag/imaging_report.html", section=section, ep=key, menu=menu, o=o, r=r, files=files,
                               trail=trail, sig=signatures(trail, r) if r else {}, editable=editable, st=st,
                               level_name=level_name, pacs=pacs_link(st, o, o["mrn"]))

    @bp.route("/report/<int:oid>/print")
    def print_report(oid):
        guard("print")
        db = get_db()
        o = get_order(db, oid, section)
        r = db.execute("SELECT * FROM diag_results WHERE order_id = ? AND status = 'Authorised'", (oid,)).fetchone()
        if r is None:
            flash("Only authorised reports can be printed.", "error")
            return redirect(url_for(f"{key}.report", oid=oid))
        values, files, trail = result_parts(db, r)
        audit("print", "diag_result", r["id"])
        db.commit()
        return render_template("diag/imaging_print.html", section=section, o=o, r=r, files=files,
                               sig=signatures(trail, r), st=settings(db, section), level_name=level_name)

    @bp.route("/authorise")
    def authorise():
        guard("view", auth_menu)
        return authorise_list(section)

    @bp.route("/authorise/<int:rid>", methods=("GET", "POST"), endpoint="authorise_result")
    def authorise_result_view(rid):
        guard("view", auth_menu)
        return authorise_result(section, rid)

    return bp


radiology = make_blueprint("Radiology")
cardiology = make_blueprint("Cardiology")
