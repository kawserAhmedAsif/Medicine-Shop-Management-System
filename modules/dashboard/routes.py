from flask import Blueprint, current_app, render_template, request
from database import get_db
from modules.auth.decorators import role_required
from modules.dashboard.services import get_dashboard_summary

dashboard_bp = Blueprint("dashboard", __name__, url_prefix="/dashboard")


@dashboard_bp.route("/")
@role_required("admin", "manager")
def index():
    default_days = current_app.config.get("NEAR_EXPIRY_DAYS", 30)
    days = request.args.get("days", default=default_days, type=int)
    if days is None or days < 1:
        days = default_days
    summary = get_dashboard_summary(get_db(), near_expiry_days=days)
    return render_template("dashboard/index.html", summary=summary)
