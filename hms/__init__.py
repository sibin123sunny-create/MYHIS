import os
import secrets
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


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    os.makedirs(app.instance_path, exist_ok=True)
    app.config.from_mapping(
        DATABASE=os.path.join(app.instance_path, "hms.sqlite"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=8 * 3600,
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
            if not sent or sent != session.get("_csrf"):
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
    app.jinja_env.globals.update(csrf_token=csrf_token, age=age, today=lambda: date.today().isoformat(),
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

    @app.errorhandler(400)
    def bad_request(e):
        from flask import render_template
        return render_template("error.html", code=400, message=e.description), 400

    return app
