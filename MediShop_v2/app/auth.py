"""Authentication, sessions, RBAC decorators."""
import secrets
import time
from datetime import datetime, timedelta
from functools import wraps

from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from . import rate_limited
from .db import get_db
from .services import ValidationError, log_activity, validate_password

bp = Blueprint("auth", __name__)

# What each role may do (checked on the SERVER for every request).
ROLE_ALLOWED = {
    "manage_users": {"admin"},
    "manage_inventory": {"manager"},
    "manage_partners": {"manager"},
    "make_sales": {"manager", "staff"},
    "view_reports": {"admin", "manager"},
    "export_reports": {"admin", "manager"},
    "view_audit": {"admin"},
}
_DUMMY_HASH = generate_password_hash("dummy-password-for-timing")


def hash_password(password):
    return generate_password_hash(password, method="scrypt")


def _wants_json():
    return request.path.startswith("/api/")


def login_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if g.user is None:
            if _wants_json():
                return jsonify(ok=False, error="Please sign in."), 401
            return redirect(url_for("auth.login", next=request.path))
        return view(*a, **kw)

    return wrapped


def permission_required(permission):
    allowed = ROLE_ALLOWED[permission]

    def deco(view):
        @wraps(view)
        @login_required
        def wrapped(*a, **kw):
            if g.user["role"] not in allowed:
                abort(403)
            return view(*a, **kw)

        return wrapped

    return deco


def admin_required(view):
    """Administrator only: user management, audit log."""
    return permission_required("manage_users")(view)


def pharmacist_required(view):
    """Pharmacist = the 'manager' role (shop owner / pharmacist in charge): inventory, purchases, partners."""
    return permission_required("manage_inventory")(view)


manager_required = pharmacist_required


def _safe_next(target):
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return None


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("reports.dashboard"))
    if request.method == "POST":
        cfg = current_app.config
        if cfg["RATE_LIMIT_ENABLED"] and rate_limited(f"login:{request.remote_addr}", 20, 60):
            abort(429)
        username = (request.form.get("username") or "").strip().lower()[:50]
        password = (request.form.get("password") or "")[:200]
        db = get_db()
        user = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        now = datetime.now()
        locked = bool(user and user["locked_until"] and datetime.fromisoformat(user["locked_until"]) > now)
        ok = False
        if user and not locked:
            ok = bool(user["is_active"]) and check_password_hash(user["password_hash"], password)
        else:
            check_password_hash(_DUMMY_HASH, password)  # keep timing similar
        if ok:
            db.execute("UPDATE users SET failed_attempts=0, locked_until=NULL WHERE id=?", (user["id"],))
            session.clear()
            session["user_id"] = user["id"]
            session["csrf"] = secrets.token_urlsafe(32)
            session["login_at"] = int(time.time())
            session.permanent = True
            log_activity(db, user["id"], "LOGIN", "", request.remote_addr)
            return redirect(_safe_next(request.args.get("next")) or url_for("reports.dashboard"))
        if user and not locked:
            attempts = user["failed_attempts"] + 1
            until = None
            if attempts >= cfg["MAX_LOGIN_ATTEMPTS"]:
                until = (now + timedelta(minutes=cfg["LOCKOUT_MINUTES"])).isoformat(timespec="seconds")
                attempts = 0
            db.execute("UPDATE users SET failed_attempts=?, locked_until=? WHERE id=?", (attempts, until, user["id"]))
            if until:
                log_activity(db, user["id"], "ACCOUNT_LOCKED", f"until {until}", request.remote_addr)
        log_activity(db, user["id"] if user else None, "LOGIN_FAILED", f"username={username[:30]}", request.remote_addr)
        if locked:
            flash("Too many failed attempts. Please try again in a few minutes.", "error")
        else:
            flash("Invalid username or password.", "error")
        return render_template("login.html"), 401
    return render_template("login.html")


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    log_activity(get_db(), g.user["id"], "LOGOUT", "", request.remote_addr)
    session.clear()
    flash("You have been signed out.", "success")
    return redirect(url_for("auth.login"))


@bp.route("/account/password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        db = get_db()
        if rate_limited(f"pw:{g.user['id']}", 10, 300) and current_app.config["RATE_LIMIT_ENABLED"]:
            abort(429)
        row = db.execute("SELECT password_hash FROM users WHERE id=?", (g.user["id"],)).fetchone()
        try:
            if not check_password_hash(row["password_hash"], request.form.get("current", "")):
                raise ValidationError("Current password is incorrect.")
            new = request.form.get("new", "")
            if new != request.form.get("confirm", ""):
                raise ValidationError("New passwords do not match.")
            validate_password(new, g.user["username"])
            db.execute("UPDATE users SET password_hash=? WHERE id=?", (hash_password(new), g.user["id"]))
            log_activity(db, g.user["id"], "PASSWORD_CHANGED", "", request.remote_addr)
            flash("Password updated.", "success")
            return redirect(url_for("reports.dashboard"))
        except ValidationError as exc:
            flash(str(exc), "error")
    return render_template("password.html")
