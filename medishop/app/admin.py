"""User administration (admin only) and audit log viewer."""
import sqlite3

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .auth import hash_password, permission_required
from .db import get_db
from .services import ROLES, ValidationError, clean_text, log_activity, validate_password

bp = Blueprint("admin", __name__)


@bp.route("/users")
@permission_required("manage_users")
def users():
    rows = get_db().execute("SELECT id, username, full_name, role, is_active, created_at FROM users ORDER BY id").fetchall()
    return render_template("users.html", users=rows)


@bp.route("/users/new", methods=["GET", "POST"])
@permission_required("manage_users")
def user_new():
    if request.method == "POST":
        f = request.form
        db = get_db()
        try:
            username = clean_text(f.get("username"), "Username", 30).lower()
            if not username.replace("_", "").replace(".", "").isalnum():
                raise ValidationError("Username may contain only letters, digits, dot and underscore.")
            name = clean_text(f.get("full_name"), "Full name", 80)
            role = f.get("role")
            if role not in ROLES:
                raise ValidationError("Choose a valid role.")
            validate_password(f.get("password", ""))
            db.execute("INSERT INTO users (username, full_name, password_hash, role) VALUES (?,?,?,?)",
                       (username, name, hash_password(f["password"]), role))
            log_activity(db, g.user["id"], "USER_CREATED", f"{username} ({role})", request.remote_addr)
            flash("User created.", "success")
            return redirect(url_for("admin.users"))
        except sqlite3.IntegrityError:
            flash("That username is already taken.", "error")
        except ValidationError as exc:
            flash(str(exc), "error")
        return render_template("user_form.html", f=f), 400
    return render_template("user_form.html", f={})


def _target(uid):
    row = get_db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if row is None:
        abort(404)
    return row


@bp.route("/users/<int:uid>/toggle", methods=["POST"])
@permission_required("manage_users")
def user_toggle(uid):
    u = _target(uid)
    if u["id"] == g.user["id"]:
        flash("You cannot deactivate your own account.", "error")
    else:
        db = get_db()
        db.execute("UPDATE users SET is_active = 1 - is_active, failed_attempts=0, locked_until=NULL WHERE id=?", (uid,))
        log_activity(db, g.user["id"], "USER_TOGGLED", u["username"], request.remote_addr)
        flash("User status changed.", "success")
    return redirect(url_for("admin.users"))


@bp.route("/users/<int:uid>/role", methods=["POST"])
@permission_required("manage_users")
def user_role(uid):
    u = _target(uid)
    role = request.form.get("role")
    if role not in ROLES:
        flash("Choose a valid role.", "error")
    elif u["id"] == g.user["id"]:
        flash("You cannot change your own role.", "error")
    else:
        db = get_db()
        db.execute("UPDATE users SET role=? WHERE id=?", (role, uid))
        log_activity(db, g.user["id"], "USER_ROLE_CHANGED", f"{u['username']} -> {role}", request.remote_addr)
        flash("Role updated.", "success")
    return redirect(url_for("admin.users"))


@bp.route("/users/<int:uid>/reset", methods=["POST"])
@permission_required("manage_users")
def user_reset(uid):
    u = _target(uid)
    try:
        validate_password(request.form.get("password", ""))
        db = get_db()
        db.execute("UPDATE users SET password_hash=?, failed_attempts=0, locked_until=NULL WHERE id=?",
                   (hash_password(request.form["password"]), uid))
        log_activity(db, g.user["id"], "PASSWORD_RESET", u["username"], request.remote_addr)
        flash("Password reset.", "success")
    except ValidationError as exc:
        flash(str(exc), "error")
    return redirect(url_for("admin.users"))


@bp.route("/logs")
@permission_required("manage_users")
def logs():
    rows = get_db().execute(
        "SELECT l.*, u.username FROM activity_logs l LEFT JOIN users u ON u.id=l.user_id ORDER BY l.id DESC LIMIT 300").fetchall()
    return render_template("logs.html", rows=rows)
