"""MediShop / MSMS - Flask application factory."""
import logging
import os
import secrets
import time
from collections import defaultdict, deque
from datetime import timedelta
from logging.handlers import RotatingFileHandler

from flask import Flask, abort, g, jsonify, redirect, render_template, request, session, url_for

from . import db
from .rbac import ROLE_LABELS, has_permission
from .services import format_money


def _load_dotenv(path):
    """Tiny .env reader (no extra dependency). Real environment variables win."""
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_hits = defaultdict(deque)


def rate_limited(key, limit, window):
    """Simple in-memory limiter (per process). Returns True if the caller must be blocked."""
    now = time.monotonic()
    q = _hits[key]
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= limit:
        return True
    q.append(now)
    return False


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    root = os.path.dirname(app.root_path)
    _load_dotenv(os.path.join(root, ".env"))
    os.makedirs(app.instance_path, exist_ok=True)

    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
        DATABASE=os.environ.get("DATABASE_PATH") or os.path.join(app.instance_path, "medishop.db"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "0") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(minutes=int(os.environ.get("SESSION_MINUTES", "30"))),
        MAX_CONTENT_LENGTH=1024 * 1024,
        NEAR_EXPIRY_DAYS=30,
        MAX_LOGIN_ATTEMPTS=5,
        LOCKOUT_MINUTES=5,
        RATE_LIMIT_ENABLED=True,
        ABSOLUTE_SESSION_HOURS=int(os.environ.get("ABSOLUTE_SESSION_HOURS", "12")),
        TAX_RATE_PERCENT=os.environ.get("TAX_RATE_PERCENT", "0"),
        CURRENCY_SYMBOL=os.environ.get("CURRENCY_SYMBOL", "\u09f3"),
        SHOP_NAME=os.environ.get("SHOP_NAME", "MediShop"),
    )
    if test_config:
        app.config.update(test_config)
    if not os.path.isabs(app.config["DATABASE"]) and app.config["DATABASE"] != ":memory:":
        app.config["DATABASE"] = os.path.join(root, app.config["DATABASE"])

    if not app.testing:
        handler = RotatingFileHandler(os.path.join(app.instance_path, "medishop.log"), maxBytes=500_000, backupCount=3)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        app.logger.addHandler(handler)
        app.logger.setLevel(logging.INFO)

    # make sure the schema exists (safe to run repeatedly)
    conn = db.connect(app.config["DATABASE"])
    db.init_schema(conn)
    conn.close()
    app.teardown_appcontext(db.close_db)

    # ------------------------------------------------------------ template helpers
    app.jinja_env.filters["money"] = format_money
    app.jinja_env.globals["csrf_token"] = lambda: session.get("csrf", "")
    app.jinja_env.globals["can"] = lambda perm: bool(g.get("user")) and has_permission(db.get_db(), g.user["role"], perm)
    app.jinja_env.globals["ROLE_LABELS"] = ROLE_LABELS
    app.jinja_env.globals["unread_notifications"] = lambda: (
        db.get_db().execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND is_read=0", (g.user["id"],)).fetchone()[0]
        if g.get("user") else 0)
    app.jinja_env.globals["TEAM"] = ["Kawser Ahmed Asif", "Esha Khan", "Joachim Badhon Boiragee"]

    # ------------------------------------------------------------ request hooks
    @app.before_request
    def load_user_and_csrf():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        g.user = None
        uid = session.get("user_id")
        if uid is not None and time.time() - session.get("login_at", 0) > app.config["ABSOLUTE_SESSION_HOURS"] * 3600:
            session.clear()  # hard cap on session age, however active the user is
            session["csrf"] = secrets.token_urlsafe(32)
            uid = None
        if uid is not None:
            row = db.get_db().execute(
                "SELECT id, username, full_name, role, is_active FROM users WHERE id=?", (uid,)
            ).fetchone()
            if row and row["is_active"]:
                g.user = row
                session.permanent = True  # sliding idle timeout
            else:
                session.pop("user_id", None)
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
            if not secrets.compare_digest(sent.encode(), session["csrf"].encode()):
                abort(400, "Security token missing or invalid. Please reload the page and try again.")

    # Customers may only reach their own portal, their own invoices and account pages. Deny-by-default for everything else.
    CUSTOMER_ENDPOINTS = {"people.portal", "people.portal_purchases", "people.portal_profile", "sales.invoice", "auth.logout",
                          "auth.change_password", "notifications.inbox", "notifications.mark_read", "static", "index"}

    @app.before_request
    def isolate_customers():
        if g.user is not None and g.user["role"] == "customer" and request.endpoint not in CUSTOMER_ENDPOINTS:
            abort(403)

    @app.after_request
    def security_headers(resp):
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "form-action 'self'; frame-ancestors 'none'; base-uri 'self'; object-src 'none'"
        )
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if request.endpoint != "static":
            resp.headers["Cache-Control"] = "no-store"
        if app.config["SESSION_COOKIE_SECURE"]:
            resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return resp

    # ------------------------------------------------------------ errors (no internal details leaked)
    def _err(code, title, message):
        if request.path.startswith("/api/"):
            return jsonify(ok=False, error=message), code
        return render_template("error.html", code=code, title=title, message=message), code

    @app.errorhandler(400)
    def e400(e):
        return _err(400, "Bad request", getattr(e, "description", "Bad request."))

    @app.errorhandler(401)
    def e401(e):
        return _err(401, "Sign in required", "Please sign in to continue.")

    @app.errorhandler(403)
    def e403(e):
        return _err(403, "Access denied", "You do not have permission to open this page.")

    @app.errorhandler(404)
    def e404(e):
        return _err(404, "Page not found", "The page you asked for does not exist.")

    @app.errorhandler(405)
    def e405(e):
        return _err(405, "Method not allowed", "This action is not allowed here.")

    @app.errorhandler(413)
    def e413(e):
        return _err(413, "Too large", "The submitted data is too large.")

    @app.errorhandler(429)
    def e429(e):
        return _err(429, "Too many requests", "Please slow down and try again shortly.")

    @app.errorhandler(500)
    def e500(e):
        app.logger.exception("Unhandled error")
        return _err(500, "Server error", "Something went wrong. Please try again.")

    # ------------------------------------------------------------ blueprints
    from . import auth, inventory, partners, sales, reports, admin, discounts, people, manufacturers, notifications

    for module in (auth, inventory, partners, sales, reports, admin, discounts, people, manufacturers, notifications):
        app.register_blueprint(module.bp)

    @app.route("/")
    def index():
        if g.user and g.user["role"] == "customer":
            return redirect(url_for("people.portal"))
        return redirect(url_for("reports.dashboard" if g.user else "auth.login"))

    return app
