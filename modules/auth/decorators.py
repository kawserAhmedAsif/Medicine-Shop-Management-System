from functools import wraps
from flask import abort, flash, redirect, session, url_for
from modules.auth.services import has_permission


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            flash("Please log in to continue.", "warning")
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)

    return wrapped


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not session.get("user_id"):
                flash("Please log in to continue.", "warning")
                return redirect(url_for("auth.login"))
            if not has_permission(session.get("role"), roles):
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator
