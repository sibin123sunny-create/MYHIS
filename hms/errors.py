"""Error conventions (ARCHITECTURE.md 12, API.md 7).

- Engines raise RuleError("why, and what to do") when a business rule refuses an action. The app-wide handler
  rolls the transaction back and, for a page, flashes the message and goes back to the page the user came from
  (409 JSON for a JSON endpoint). Views may still catch it themselves to re-render a form.
- Views that answer the application's scripts are marked @json_endpoint (JSON data, or an HTML fragment such as
  emr.note_form). Every error they raise (400, 401, 403, 404, 409, 413, 500) comes back as
  {"ok": false, "error": "<message for the user>"} with the HTTP status, never as an HTML page or a redirect to
  the sign-in page. Scripts call them through hmsJSON() in static/api.js.
"""
from flask import current_app, flash, g, jsonify, redirect, request, url_for


class RuleError(Exception):
    """A business rule refuses the action. The message is shown to the user."""

    status = 409

    def __init__(self, message, back=None):
        super().__init__(message)
        self.message = message
        self.back = back  # page to return to; default: the form's back / next field, else the referring page


def json_endpoint(view):
    """Mark a view as answering scripts with JSON (also on errors). Order among decorators doesn't matter:
    functools.wraps copies the mark to the wrappers."""
    view.json_endpoint = True
    return view


def is_json_request():
    view = current_app.view_functions.get(request.endpoint) if request.endpoint else None
    return bool(getattr(view, "json_endpoint", False))


def json_error(message, status, **extra):
    from .i18n import message as translated  # the user's language (phase 55b)
    return jsonify({"ok": False, "error": translated(message), **extra}), status


MESSAGES = {
    400: "The request was not valid. Reload the page and try again.",
    401: "You have been signed out. Sign in again and retry.",
    403: "You don't have permission to do that.",
    404: "That page or record doesn't exist.",
    405: "That action isn't allowed here.",
    409: "That can't be done now.",
    413: "That file is too large to upload.",
    429: "Too many requests. Wait a moment and try again.",
    503: "The system is busy: your last step was not saved. Go back, check what is shown and try again.",
    500: "Something went wrong on the server. Nothing was saved. Try again, and tell IT if it keeps happening.",
}


def signed_out_response():
    """What an anonymous request gets: the sign-in page, or 401 JSON for a script."""
    if is_json_request():
        return json_error(MESSAGES[401], 401)
    return redirect(url_for("auth.login", next=request.path))


def register(app):
    from flask import render_template
    from werkzeug.exceptions import HTTPException

    from . import dbapi
    from .auth import safe_path
    from .db import close_db, get_db

    @app.errorhandler(HTTPException)
    def http_error(e):
        code = e.code or 500
        # abort(400, "…") carries a message meant for the user; the default descriptions are Werkzeug's
        custom = e.description if e.description != type(e).description else None
        message = custom or MESSAGES.get(code) or e.name
        if is_json_request():
            return json_error(message, code)
        if code not in MESSAGES:  # 3xx-style or exotic codes: Werkzeug's own response
            return e
        return render_template("error.html", code=code, message=message), code

    @app.errorhandler(500)
    def server_error(e):
        # the exception itself is already in the log (Flask logs unhandled errors before calling this);
        # the request's transaction is never committed, so nothing was saved
        if g.get("db") is not None:
            g.db.rollback()  # PostgreSQL answers nothing more in a failed transaction, and the page below reads
        if is_json_request():
            return json_error("Server error", 500)
        return render_template("error.html", code=500, message=MESSAGES[500]), 500

    @app.errorhandler(dbapi.OperationalError)
    def database_error(e):
        """Another save held the lock too long, or two waited for each other (57d-4 rule 8). Never repeated automatically."""
        if not dbapi.is_busy(e):
            raise e  # the 500 page and the log
        close_db()  # undoes what is open
        g.busy = True  # the page below only reads: don't wait for the lock again
        app.logger.warning("busy: %s could not save (%s)", request.endpoint, type(e).__name__)
        if is_json_request():
            body, code = json_error(MESSAGES[503], 503)
        else:
            body, code = render_template("error.html", code=503, message=MESSAGES[503]), 503
        return body, code, {"Retry-After": "5"}

    @app.errorhandler(RuleError)
    def rule_error(e):
        get_db().rollback()
        if is_json_request():
            return json_error(e.message, e.status)
        flash(e.message, "error")
        back = safe_path(e.back or request.form.get("back") or request.form.get("next"))
        if not back and request.referrer:
            from urllib.parse import urlsplit
            ref = urlsplit(request.referrer)
            if ref.netloc == request.host:
                back = safe_path(ref.path + (f"?{ref.query}" if ref.query else ""))
        return redirect(back or url_for("dashboard.index"))
