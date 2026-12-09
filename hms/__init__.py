import logging
import os
import secrets
from logging.handlers import RotatingFileHandler
from datetime import date, datetime

from flask import Flask, abort, request, session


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
    if test_config:
        app.config.update(test_config)
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = _secret_key(app.instance_path)

    from . import db
    db.register(app)
    app.config.setdefault("MAX_CONTENT_LENGTH", 5 * 1024 * 1024)  # photo uploads
    app.config.setdefault("MAX_FORM_MEMORY_SIZE", 5 * 1024 * 1024)  # template images and drawings
    app.config.setdefault("UPLOAD_DIR", os.path.join(app.instance_path, "uploads"))
    os.makedirs(app.config["UPLOAD_DIR"], exist_ok=True)
    if os.path.exists(app.config["DATABASE"]):
        with app.app_context():  # add any new registry fields to an existing database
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
    # Templates still use inline <script> blocks and on* handlers, so scripts allow 'unsafe-inline';
    # everything else is limited to this server.
    csp = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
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
        if resp.mimetype == "text/html":
            h.setdefault("Cache-Control", "no-store")  # patient pages stay out of the browser cache
        return resp

    # --- CSRF protection for every form POST -------------------------------------------
    def csrf_token():
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_urlsafe(32)
        return session["_csrf"]

    @app.before_request
    def check_csrf():
        if request.endpoint == "clinicalmaster.icd10_import":
            request.max_content_length = 32 * 1024 * 1024  # a full ICD-10 code list
        if request.method == "POST" and not app.config.get("WTF_CSRF_DISABLED"):
            sent = request.form.get("_csrf") or request.headers.get("X-CSRF-Token")
            expected = session.get("_csrf")
            if not sent or not expected or not secrets.compare_digest(sent.encode(), expected.encode()):
                abort(400, "Invalid or missing form token. Reload the page and try again.")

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
    app.jinja_env.globals.update(csrf_token=csrf_token, safe_path=safe_path, age=age, today=lambda: date.today().isoformat(),
                                 STATUS_CLASS=STATUS_CLASS, visit_editable=encounters_editable,
                                 critical_header=critical_header, FLAG_LABEL=FLAG_LABEL, crit_range=crit_range)
    app.jinja_env.filters["nice_date"] = nice_date
    app.jinja_env.filters["time12"] = lambda t: datetime.strptime(t, "%H:%M").strftime("%I:%M %p") if t else ""

    from . import (auth, dashboard, patients, doctors, appointments, encounters, billing, emr, nursing, assessments, employees, users,
                   settings, master, vitals_master, form_templates, clinical_notes, clinical_master, services, orders, drugs, pharmacy, lab, imaging, diag_master, diagnostics, recycle,
                   inv_master, purchase, receiving, payables, stock, vendors, allergies, critical, interactions, ipd, modules)
    for bp in (auth.bp, dashboard.bp, patients.bp, doctors.bp, appointments.bp, encounters.bp, billing.bp, emr.bp, nursing.bp, assessments.bp,
               employees.bp, users.bp, settings.bp, master.bp, vitals_master.bp, form_templates.bp, clinical_notes.bp, clinical_master.bp,
               services.bp, orders.bp, drugs.bp, drugs.emr_bp, pharmacy.bp, lab.bp, imaging.radiology, imaging.cardiology, diag_master.bp, diagnostics.bp,
               recycle.bp, inv_master.bp, purchase.api, purchase.pr, purchase.rfq, purchase.po, receiving.grn,
               receiving.preturn, payables.sinvoice, payables.spay, stock.stock, stock.transfers, stock.adjust, stock.entry, stock.sreq, vendors.bp,
               pharmacy.ip, allergies.bp, critical.bp, interactions.bp,
               ipd.ipsetup, ipd.adt, ipd.ipemr, ipd.ipbill):
        app.register_blueprint(bp)
    modules.register(app)  # after blueprints, so the signed-in user is already loaded

    @app.errorhandler(403)
    def forbidden(e):
        from flask import render_template
        return render_template("error.html", code=403, message="You don't have permission to do that."), 403

    @app.errorhandler(404)
    def not_found(e):
        from flask import render_template
        return render_template("error.html", code=404, message="That page or record doesn't exist."), 404

    @app.errorhandler(413)
    def too_large(e):
        from flask import render_template
        return render_template("error.html", code=413, message="That file is too large to upload."), 413

    @app.errorhandler(500)
    def server_error(e):
        # the exception itself is already in the log (Flask logs unhandled errors before calling this)
        from flask import render_template
        return render_template("error.html", code=500, message="Something went wrong on the server. "
                               "Nothing was saved. Try again, and tell IT if it keeps happening."), 500

    @app.errorhandler(400)
    def bad_request(e):
        from flask import render_template
        return render_template("error.html", code=400, message=e.description), 400

    return app
