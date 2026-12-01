from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from database import get_db
from modules.auth.decorators import login_required, role_required
from modules.auth.services import (
    VALID_ROLES,
    authenticate_user,
    create_user,
    delete_user,
    list_users,
    update_user_role,
)

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        user = authenticate_user(get_db(), username, password)
        if user:
            session.clear()
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session["role"] = user["role"]
            flash(f"Welcome back, {user['username']}!", "success")
            return redirect(url_for("index"))
        flash("Invalid username or password.", "danger")
    return render_template("auth/login.html")


@auth_bp.route("/logout")
@login_required
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("auth.login"))


@auth_bp.route("/users", methods=["GET", "POST"])
@role_required("admin")
def manage_users():
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action", "create")
        try:
            if action == "create":
                create_user(
                    db,
                    request.form.get("username", ""),
                    request.form.get("password", ""),
                    request.form.get("role", ""),
                )
                flash("User account created successfully.", "success")
            elif action == "update_role":
                update_user_role(
                    db,
                    int(request.form.get("user_id", 0)),
                    request.form.get("role", ""),
                )
                flash("User role updated.", "success")
            elif action == "delete":
                delete_user(
                    db,
                    int(request.form.get("user_id", 0)),
                    int(session["user_id"]),
                )
                flash("User deleted.", "info")
        except ValueError as exc:
            flash(str(exc), "danger")
        return redirect(url_for("auth.manage_users"))

    users = list_users(db)
    return render_template("auth/users.html", users=users, roles=VALID_ROLES)
