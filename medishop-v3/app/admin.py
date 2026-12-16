"""User administration (admin only) and audit log viewer."""
import sqlite3

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .auth import hash_password, permission_required
from .db import get_db
from .rbac import assignable_roles, can_manage_role
from .services import ROLES, ValidationError, clean_text, log_activity, validate_password

bp = Blueprint("admin", __name__)


@bp.route("/users")
@permission_required("manage_users")
def users():
    rows = get_db().execute("SELECT id, username, full_name, role, is_active, created_at FROM users ORDER BY id").fetchall()
    return render_template("users.html", users=rows, assignable=assignable_roles(g.user["role"]),
                           manageable={r["id"] for r in rows if can_manage_role(g.user["role"], r["role"]) and r["id"] != g.user["id"]})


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
            if role not in ROLES or not can_manage_role(g.user["role"], role):
                raise ValidationError("You are not allowed to create users with that role.")
            validate_password(f.get("password", ""), username)
            db.execute("INSERT INTO users (username, full_name, password_hash, role) VALUES (?,?,?,?)",
                       (username, name, hash_password(f["password"]), role))
            log_activity(db, g.user["id"], "USER_CREATED", f"{username} ({role})", request.remote_addr)
            flash("User created.", "success")
            return redirect(url_for("admin.users"))
        except sqlite3.IntegrityError:
            flash("That username is already taken.", "error")
        except ValidationError as exc:
            flash(str(exc), "error")
        return render_template("user_form.html", f=f, assignable=assignable_roles(g.user["role"])), 400
    return render_template("user_form.html", f={}, assignable=assignable_roles(g.user["role"]))


def _target(uid):
    """Loads the user and enforces the hierarchy: you can only manage users who rank below you."""
    row = get_db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if row is None:
        abort(404)
    if row["id"] != g.user["id"] and not can_manage_role(g.user["role"], row["role"]):
        abort(403)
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
    if role not in ROLES or not can_manage_role(g.user["role"], role):
        flash("You are not allowed to assign that role.", "error")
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
        validate_password(request.form.get("password", ""), u["username"])
        db = get_db()
        db.execute("UPDATE users SET password_hash=?, failed_attempts=0, locked_until=NULL WHERE id=?",
                   (hash_password(request.form["password"]), uid))
        log_activity(db, g.user["id"], "PASSWORD_RESET", u["username"], request.remote_addr)
        flash("Password reset.", "success")
    except ValidationError as exc:
        flash(str(exc), "error")
    return redirect(url_for("admin.users"))


def _log_rows(action, q, limit):
    sql = "SELECT l.*, u.username FROM activity_logs l LEFT JOIN users u ON u.id=l.user_id WHERE 1=1"
    args = []
    if action:
        sql += " AND l.action=?"
        args.append(action)
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        sql += " AND (l.details LIKE ? ESCAPE '\\' OR u.username LIKE ? ESCAPE '\\' OR l.ip_address LIKE ? ESCAPE '\\')"
        args += [like, like, like]
    return get_db().execute(sql + " ORDER BY l.id DESC LIMIT ?", (*args, limit)).fetchall()


@bp.route("/logs")
@permission_required("view_audit")
def logs():
    action = (request.args.get("action") or "")[:40]
    q = (request.args.get("q") or "").strip()[:60]
    actions = [r[0] for r in get_db().execute("SELECT DISTINCT action FROM activity_logs ORDER BY action")]
    return render_template("logs.html", rows=_log_rows(action, q, 300), actions=actions, action=action, q=q)


@bp.route("/logs/export")
@permission_required("view_audit")
def logs_export():
    from .exports import audit_log_workbook, send_workbook
    action = (request.args.get("action") or "")[:40]
    q = (request.args.get("q") or "").strip()[:60]
    rows = _log_rows(action, q, 20000)
    log_activity(get_db(), g.user["id"], "REPORT_EXPORTED", f"audit-log rows={len(rows)}", request.remote_addr)
    return send_workbook(audit_log_workbook(rows, g.user["full_name"]), "audit-log")


# ------------------------------------------------------------------------------------------- roles & permissions
@bp.route("/roles", methods=["GET", "POST"])
@permission_required("manage_roles")
def roles():
    """Permission matrix. The Super Administrator always keeps everything; the customer role is fixed to the portal."""
    from .seed import DEFAULT_PERMISSIONS, PERMISSION_LABELS
    db = get_db()
    editable_roles = ["admin", "manager", "staff"]
    perms = [p for p in DEFAULT_PERMISSIONS if p != "customer_portal"]
    current = {(r["role"], r["permission"]) for r in db.execute("SELECT role, permission FROM role_permissions")}
    if request.method == "POST":
        wanted = {(role, p) for role in editable_roles for p in perms if request.form.get(f"{role}:{p}")}
        before = {(r, p) for (r, p) in current if r in editable_roles}
        added, removed = sorted(wanted - before), sorted(before - wanted)
        for role, p in added:
            db.execute("INSERT OR IGNORE INTO role_permissions (role, permission) VALUES (?,?)", (role, p))
        for role, p in removed:
            db.execute("DELETE FROM role_permissions WHERE role=? AND permission=?", (role, p))
        if added or removed:
            log_activity(db, g.user["id"], "PERMISSION_CHANGED",
                         "; ".join([f"+{r}:{p}" for r, p in added] + [f"-{r}:{p}" for r, p in removed])[:500], request.remote_addr)
        flash("Permissions saved." if (added or removed) else "No changes.", "success")
        return redirect(url_for("admin.roles"))
    return render_template("roles.html", roles=editable_roles, perms=perms, labels=PERMISSION_LABELS, current=current)
