import logging
import os
import secrets
from logging.handlers import RotatingFileHandler
from datetime import date, datetime, timedelta

from flask import Flask, abort, g, request, session


def _secret_key(instance_path):
    env = os.environ.get("HMS_SECRET_KEY")
    if env:
        return env
    path = os.path.join(instance_path, "secret_key")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        return f.read().strip()


def _setup_logging(app):
    """Warnings and errors (with tracebacks) go to a rotating file, instance/logs/hms.log by default.
    Off while testing unless LOG_DIR is given. Log record ids, never patient details or passwords."""
    if app.testing and not app.config.get("LOG_DIR"):
        return
    folder = app.config.get("LOG_DIR") or os.path.join(app.instance_path, "logs")
    os.makedirs(folder, exist_ok=True)
    handler = RotatingFileHandler(os.path.join(folder, "hms.log"), maxBytes=2 * 1024 * 1024,
                                  backupCount=5, encoding="utf-8", delay=True)
    handler.setLevel(logging.WARNING)

    class Context(logging.Filter):
        def filter(self, record):
            from flask import g, has_request_context
            record.where = "-"
            if has_request_context():
                user = g.get("user")
                record.where = f"{request.method} {request.path} user={user['id'] if user else '-'}"
            return True

    handler.addFilter(Context())
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(where)s] %(message)s"))
    for old in [h for h in app.logger.handlers if getattr(h, "hms_file", False)]:
        app.logger.removeHandler(old)  # the "hms" logger is shared by every app created in this process
        old.close()
    handler.hms_file = True
    app.logger.addHandler(handler)
    if app.logger.level == logging.NOTSET or app.logger.level > logging.WARNING:
        app.logger.setLevel(logging.WARNING)


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    os.makedirs(app.instance_path, exist_ok=True)
    app.config.from_mapping(
        DATABASE=os.path.join(app.instance_path, "hms.sqlite"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=8 * 3600,
        # behind HTTPS (reverse proxy) set HMS_HTTPS=1: cookies only over TLS, plus HSTS
        SESSION_COOKIE_SECURE=os.environ.get("HMS_HTTPS") == "1",
        LOGIN_MAX_FAILURES=5,  # per username, since its last successful sign-in
        LOGIN_MAX_IP_FAILURES=20,  # per address
        LOGIN_LOCK_MINUTES=15,
    )
    app.config.setdefault("JSON_RATE_LIMIT", 120)  # script calls per user and endpoint per minute (OWASP API4)
    app.config.setdefault("TRUSTED_ORIGINS", [o.strip().rstrip("/") for o in os.environ.get("HMS_TRUSTED_ORIGINS", "").split(",") if o.strip()])
    if test_config:
        app.config.update(test_config)
    # OWASP ASVS 3.4.4: the "__Host-" prefix makes the browser send the cookie only to this exact host over HTTPS
    if app.config.get("SESSION_COOKIE_SECURE"):
        app.config["SESSION_COOKIE_NAME"] = "__Host-hms_session"
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = _secret_key(app.instance_path)

    from . import db, dbapi
    app.config.setdefault("DATABASE_URL", os.environ.get("HMS_DATABASE_URL", ""))  # a secret: never log or show it
    app.config.setdefault("MULTI_FACILITY", os.environ.get("HMS_MULTI_FACILITY") == "yes")  # E2: allows a second facility (PostgreSQL only)
    engine = dbapi.check_engine(app.config["DATABASE_URL"])
    db.register(app)
    app.config.setdefault("MAX_CONTENT_LENGTH", 5 * 1024 * 1024)  # photo uploads
    app.config.setdefault("MAX_FORM_MEMORY_SIZE", 5 * 1024 * 1024)  # template images and drawings
    app.config.setdefault("MAX_FORM_PARTS", 2000)  # a full periodontal chart posts about 900 fields
    app.config.setdefault("UPLOAD_DIR", os.path.join(app.instance_path, "uploads"))
    os.makedirs(app.config["UPLOAD_DIR"], exist_ok=True)
    with app.app_context():  # bring an existing database up to date; `flask init-db` makes a new one
        if engine == "postgresql":
            from .pg.connection import check_server
            check_server(db.get_db())
            exists = dbapi.table_exists(db.get_db(), "upgrade_steps")
        else:
            exists = os.path.exists(app.config["DATABASE"])
        if exists:
            db.migrate()

    _setup_logging(app)

    # Behind a reverse proxy (ARCHITECTURE.md 14.2) every request comes from the proxy's address, which would
    # make the per-address sign-in lockout lock out everyone. HMS_PROXY_COUNT = number of trusted proxies in
    # front of the app (usually 1): the client address and scheme are then read from X-Forwarded-For /
    # X-Forwarded-Proto. Leave it unset when browsers connect directly (the headers could be forged).
    proxies = int(app.config.get("PROXY_COUNT") or os.environ.get("HMS_PROXY_COUNT") or 0)
    if proxies > 0:
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxies, x_proto=proxies)

    # --- security headers on every response ---------------------------------------------
    # Scripts come only from static/*.js (no inline <script> code or on…= handlers: see static/common.js);
    # style attributes are still used, so styles allow 'unsafe-inline'.
    csp = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
           "img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; object-src 'none'; "
           "base-uri 'self'; form-action 'self'; frame-ancestors 'none'")

    @app.after_request
    def security_headers(resp):
        h = resp.headers
        h.setdefault("Content-Security-Policy", csp)
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "same-origin")
        if app.config.get("SESSION_COOKIE_SECURE"):
            h.setdefault("Strict-Transport-Security", "max-age=31536000")
        h.setdefault("Permissions-Policy", "camera=(self), microphone=(), geolocation=(), payment=()")
        h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if resp.mimetype in ("text/html", "application/json", "text/csv"):
            h.setdefault("Cache-Control", "no-store")  # patient pages, data and exports stay out of the browser cache
        return resp

    @app.after_request
    def record_views(resp):
        from .security import log_view
        return log_view(resp)  # who opened which patient record (security.VIEW_LOG)

    # endpoints that work without a tab key (sign-in, its second step, sign-out, the tab check, public pages)
    from .modules import PUBLIC_ENDPOINTS
    TAB_FREE = set(PUBLIC_ENDPOINTS) | {"auth.login", "auth.mfa", "auth.logout", "auth.tab_check", "static"}

    def tab_guard_on():
        return bool(getattr(g, "user", None)) and app.config.get("TAB_GUARD", True) and request.endpoint not in TAB_FREE

    # --- CSRF protection for every form POST -------------------------------------------
    def csrf_token():
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_urlsafe(32)
        return session["_csrf"]

    @app.before_request
    def check_csrf():
        if request.endpoint == "clinicalmaster.icd10_import":
            request.max_content_length = 32 * 1024 * 1024  # a full ICD-10 code list
        elif request.endpoint == "codesets.import_catalogue":
            request.max_content_length = 64 * 1024 * 1024  # a full LOINC / SBS / SFDA list
        if app.config.get("WTF_CSRF_DISABLED") or request.endpoint == "icub.feed":
            return  # the ICU monitor feed is a machine call checked by its device key (icu_bundles.feed)
        from .security import cross_site_problem, rate_limited
        from .errors import is_json_request
        if request.method == "POST":
            if cross_site_problem(app):
                abort(403, "This request came from another site and was refused.")
            sent = request.form.get("_csrf") or request.headers.get("X-CSRF-Token")
            expected = session.get("_csrf")
            if not sent or not expected or not secrets.compare_digest(sent.encode(), expected.encode()):
                abort(400, "Invalid or missing form token. Reload the page and try again.")
        if (app.config.get("TAB_GUARD", True) and session.get("user_id") and request.endpoint not in TAB_FREE
                and (request.method == "POST" or is_json_request())):
            # per-tab sign-in: a form or script call must come from a tab that holds one of this sign-in's tab keys
            from .auth import tab_ok
            tok = (request.form.get("_tab") if request.method == "POST" else None) or request.headers.get("X-Tab-Token")
            if not tab_ok(tok):
                abort(403, "This tab isn't signed in. Reload it and sign in again in this tab.")
        if is_json_request() and session.get("user_id"):  # signed out: the access gate answers 401
            # script calls carry this login's token in a header (OWASP CSRF cheat sheet: custom request header):
            # an address copied from the browser's network panel and opened elsewhere is refused
            sent = request.headers.get("X-CSRF-Token") or ""
            expected = session.get("_csrf")
            if not expected or not secrets.compare_digest(sent.encode(), expected.encode()):
                abort(403, "This address can only be used from the HIS screens.")
            if request.endpoint != "auth.tab_check" and rate_limited(app):
                abort(429)

    # --- template helpers ----------------------------------------------------------------
    def age(dob):
        if not dob:
            return ""
        try:
            b = date.fromisoformat(dob)
        except ValueError:
            return ""
        t = date.today()
        return t.year - b.year - ((t.month, t.day) < (b.month, b.day))

    def nice_date(value):
        if not value:
            return ""
        try:
            return date.fromisoformat(value[:10]).strftime("%d %b %Y")
        except ValueError:
            return value

    from .inventory import STATUS_CLASS
    from .encounters import editable as encounters_editable
    from .critical import header_count as critical_header
    from .diagnostics import FLAG_LABEL, crit_range
    from .auth import safe_path
    from .ivf import couple_for_patient, encounter_partner
    from .ivf_cycles import couple_cycles
    from .dental import entry_count as dental_count
    from .ivf_cycles import expiring_count as ivf_expiring_count
    from .er import unacknowledged_count as er_unacknowledged
    from .ot import for_patient as surgery_requests_for
    from .blood_bank.requests import for_patient as blood_requests_for
    from .insurance import claims_for_bill, preauths_for
    from .contracts import share_figures
    from .db import get_db
    from .auth import take_new_tab
    app.jinja_env.globals.update(tab_guard_on=tab_guard_on, take_new_tab=take_new_tab)
    app.jinja_env.globals.update(csrf_token=csrf_token, safe_path=safe_path, age=age, today=lambda: date.today().isoformat(),
                                 STATUS_CLASS=STATUS_CLASS, visit_editable=encounters_editable,
                                 critical_header=critical_header, FLAG_LABEL=FLAG_LABEL, crit_range=crit_range,
                                 couple_for_patient=couple_for_patient, couple_partner=encounter_partner,
                                 couple_cycles=lambda cid: couple_cycles(get_db(), cid),
                                 dental_count=dental_count, ivf_expiring_count=ivf_expiring_count,
                                 er_unacknowledged=er_unacknowledged, surgery_requests_for=surgery_requests_for, blood_requests_for=blood_requests_for,
                                 preauths_for=lambda **kw: preauths_for(get_db(), **kw),
                                 claims_for_bill=lambda bid: claims_for_bill(get_db(), bid),
                                 bill_share=lambda b: share_figures(get_db(), b),
                                 soon_date=lambda days=30: (date.today() + timedelta(days=days)).isoformat())
    app.jinja_env.filters["nice_date"] = nice_date

    def security_settings():
        from .db import get_db as _gdb
        from .security import settings as _sec
        return _sec(_gdb())
    app.jinja_env.globals["security_settings"] = security_settings  # idle timeout for <body data-idle>, policy

    def einvoices_for(bid):
        """[(einvoice row, totals dict, buyer dict)] of a bill, and the seller settings (ZATCA)."""
        import json as _json
        from .db import get_db as _gdb
        from . import einvoice as _ei
        db = _gdb()
        rows = [(r, _json.loads(r["totals"]), _json.loads(r["buyer"])) for r in _ei.for_bill(db, bid)]
        return {"rows": rows, "settings": _ei.settings(db), "live": _ei.live_invoice(db, bid),
                "subs": _ei.latest_submissions(db, bid),
                "problem": _ei.issuable_problem(db, db.execute("SELECT * FROM bills WHERE id = ?", (bid,)).fetchone())}
    app.jinja_env.globals["einvoices_for"] = einvoices_for
    app.jinja_env.filters["fromjson"] = lambda t: __import__("json").loads(t) if t else None
    app.jinja_env.filters["time12"] = lambda t: datetime.strptime(t, "%H:%M").strftime("%I:%M %p") if t else ""

    from . import (auth, dashboard, patients, doctors, appointments, encounters, billing, emr, nursing, nursing_shift, mar, assessments, employees, users,
                   settings, master, vitals_master, form_templates, clinical_notes, clinical_master, services, orders, drugs, pharmacy, lab, imaging, diag_master, diagnostics, recycle,
                   inv_master, purchase, receiving, payables, stock, vendors, allergies, critical, ews, order_sets, incidents, infection, kpis, privacy, retention, downtime, dr, jobs, hl7, interactions, ipd, modules, price_lists, consent_versions, consignment, intake_output, verbal_orders, indents, encounter_types, numbering, obstetrics, labour, postnatal, nicu, icu, clinpharm, pom, controlled, compounding, protocols, pathology, microbiology, mortuary, medrecords, rehab, contracts, oncology, bill_cancel, cashier, receipts, advances, corporate, reconcile, pettycash, gl, gl_reports, hr, hr_plan, hr_recruit, hr_payroll, hr_perf, hr_exit, lab_qc, dietary, dialysis, dialysis_orders, dialysis_billing, ambulance, homecare, telemedicine, rpm, assets, helpdesk, sw_licences, frontdesk, facilities, bi_builder, portal, icu_bundles, rad_safety, onc_ext, governance, portal_extras, hr_attendance, icu_infusions, dialysis_ext, kiosk, gl_extras, mobile, ivf, ivf_cycles, ivf_billing, ivf_donors, ivf_consents, dental, dental_lab, ivf_lab, er, merge, ot, ot_tariff, ot_pac, ot_schedule, ot_case, ot_billing, insurance, reports, identity, security, codesets, einvoice, nphies, blood_bank)
    from .cssd import masters as cssd_masters, process as cssd_process, qc as cssd_qc, requests as cssd_requests, loaners as cssd_loaners, quality as cssd_quality, dashboard as cssd_dashboard
    from .blood_bank import collection as bb_collection, donors as bb_donors, masters as bb_masters, processing as bb_processing, units as bb_units, lab_tests as bb_lab_tests, requests as bb_requests, patient_lab as bb_patient_lab, issue as bb_issue, transfusion as bb_transfusion
    for bp in (auth.bp, dashboard.bp, patients.bp, doctors.bp, appointments.bp, encounters.bp, billing.bp, emr.bp, nursing.bp, nursing_shift.bp, mar.bp, mar.times_bp, assessments.bp,
               employees.bp, identity.bp, security.bp, codesets.bp, einvoice.bp, nphies.nphies, nphies.nphies_msg, nphies.elig, users.bp, settings.bp, master.bp, vitals_master.bp, form_templates.bp, clinical_notes.bp, clinical_master.bp,
               services.bp, orders.bp, drugs.bp, drugs.emr_bp, pharmacy.bp, lab.bp, imaging.radiology, imaging.cardiology, diag_master.bp, diagnostics.bp,
               recycle.bp, inv_master.bp, purchase.api, purchase.pr, purchase.rfq, purchase.po, receiving.grn,
               receiving.preturn, payables.sinvoice, payables.spay, stock.stock, stock.transfers, stock.adjust, stock.entry, stock.sreq, vendors.bp,
               pharmacy.ip, allergies.bp, critical.bp, ews.bp, order_sets.bp, order_sets.use, incidents.bp, infection.bp, kpis.bp, privacy.bp, retention.bp, downtime.bp, dr.bp, jobs.bp, hl7.bp, interactions.bp, price_lists.bp, consent_versions.bp, consignment.bp, intake_output.bp, verbal_orders.bp, verbal_orders.verify_bp, indents.bp, encounter_types.bp, numbering.bp, obstetrics.bp, labour.bp, postnatal.bp, nicu.bp, icu.bp, clinpharm.bp, pom.bp, controlled.bp, compounding.bp, compounding.doc, protocols.doc, protocols.nurse, protocols.amr, protocols.adr, pathology.bp, microbiology.bp, mortuary.bp, medrecords.bp, medrecords.doc, rehab.bp, rehab.doc, contracts.bp, oncology.bp, bill_cancel.bp, cashier.bp, receipts.bp, advances.bp, corporate.bp, reconcile.bp, pettycash.bp, gl.bp, gl_reports.bp, hr.bp, hr_plan.bp, hr_recruit.bp, hr_payroll.bp, hr_perf.bp, hr_exit.bp, lab_qc.bp, dietary.bp, dietary.doc, dietary.meals_bp, dialysis.bp, dialysis_orders.doc, ambulance.bp, homecare.bp, telemedicine.bp, rpm.bp, assets.bp, frontdesk.bp, facilities.bp, bi_builder.bp, portal.bp, portal.admin_bp, icu_bundles.bp, rad_safety.bp, onc_ext.bp, governance.bp, portal_extras.bp, portal_extras.staff_bp, hr_attendance.bp, icu_infusions.bp, dialysis_ext.bp, dialysis_ext.pbp, kiosk.bp, gl_extras.bp, mobile.bp, helpdesk.bp, sw_licences.bp, ivf.bp, ivf_cycles.bp, ivf_cycles.lab, ivf_billing.bp, ivf_donors.bp, ivf_consents.bp, ivf_consents.master, dental.bp, dental.master, dental_lab.lab, dental_lab.doc, ivf_lab.bp, er.bp, merge.bp, ot.doc, ot.bp, ot_tariff.bp, ot_pac.bp, ot_schedule.bp, ot_schedule.ward, ot_case.bp, ot_billing.bp, ot_billing.reports, insurance.preauth, insurance.claims, reports.bp,
               ipd.ipsetup, ipd.adt, ipd.ipemr, ipd.ipbill, ipd.housekeeping.bp, bb_masters.bp, bb_donors.bp, bb_donors.eq_bp, bb_collection.bp, bb_processing.bp, bb_units.bp, bb_lab_tests.bp, bb_requests.bp, bb_requests.doc, bb_patient_lab.bp, bb_issue.bp, bb_transfusion.bp, cssd_masters.bp, cssd_process.bp, cssd_qc.bp, cssd_requests.bp, cssd_requests.alloc, cssd_loaners.bp, cssd_quality.bp, cssd_dashboard.bp):
        app.register_blueprint(bp)
    from . import sites
    sites.register(app)
    from . import site_masters
    site_masters.register(app)
    from . import groupchart
    groupchart.register(app)
    from .pg import data as pg_data
    from . import data_types
    data_types.register_cli(app)  # flask clear-client-data
    pg_data.register_cli(app)  # flask pg-copy [--check]
    retention.register_cli(app)  # flask retention-run [--apply]
    downtime.register_cli(app)  # flask downtime-export [--to]
    dr.register_cli(app)  # flask dr-bundle / dr-copy / dr-pull / dr-status / dr-restore
    jobs.register_cli(app)  # flask worker [--once]
    modules.register(app)  # after blueprints, so the signed-in user is already loaded
    app.before_request(frontdesk.restricted_gate)  # FO-5: restricted records after the menu check

    from . import i18n
    i18n.register(app)  # tr() / bi() / lang(); nice_date and time12 in the user's language

    from . import errors
    errors.register(app)  # error pages, and JSON errors for @json_endpoint views

    return app
