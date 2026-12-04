from datetime import date
from flask import Blueprint, current_app, render_template, request
from database import get_db
from modules.auth.decorators import role_required
from modules.reports.services import (
    get_daily_sales_report,
    get_monthly_sales_report,
    get_stock_and_expiry_report,
)

reports_bp = Blueprint("reports", __name__, url_prefix="/reports")


@reports_bp.route("/sales")
@role_required("admin", "manager")
def sales_report():
    db = get_db()
    report_date = request.args.get("date") or date.today().isoformat()
    year_month = request.args.get("month") or date.today().strftime("%Y-%m")
    daily = get_daily_sales_report(db, report_date=report_date)
    monthly = get_monthly_sales_report(db, year_month=year_month)
    return render_template("reports/sales_report.html", daily=daily, monthly=monthly)


@reports_bp.route("/stock")
@role_required("admin", "manager")
def stock_report():
    default_days = current_app.config.get("NEAR_EXPIRY_DAYS", 30)
    days = request.args.get("days", default=default_days, type=int)
    if days is None or days < 1:
        days = default_days
    report = get_stock_and_expiry_report(get_db(), near_expiry_days=days)
    return render_template("reports/stock_report.html", report=report)
