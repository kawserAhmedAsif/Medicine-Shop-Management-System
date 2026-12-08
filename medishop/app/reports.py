"""Dashboard, reports, inventory history."""
from datetime import date, timedelta

from flask import Blueprint, current_app, g, render_template, request

from .auth import login_required, permission_required
from .db import get_db
from .services import (
    ValidationError, dashboard_stats, expiry_batches, inventory_report, low_stock_medicines, parse_date,
    purchase_report, sales_report,
)

bp = Blueprint("reports", __name__)


@bp.route("/dashboard")
@login_required
def dashboard():
    stats = dashboard_stats(get_db(), current_app.config["NEAR_EXPIRY_DAYS"])
    top = max([v for _, v in stats["chart"]] + [1])
    return render_template("dashboard.html", s=stats, chart_max=top)


@bp.route("/reports")
@permission_required("view_reports")
def reports():
    db = get_db()
    kind = request.args.get("type", "sales")
    today = date.today()
    start, end = (today - timedelta(days=30)).isoformat(), today.isoformat()
    period = request.args.get("period", "daily")
    data, error = None, None
    try:
        start = parse_date(request.args.get("start") or start, "Start date").isoformat()
        end = parse_date(request.args.get("end") or end, "End date").isoformat()
        if start > end:
            raise ValidationError("Start date must not be after end date.")
        if kind == "sales":
            data = sales_report(db, period, start, end)
        elif kind == "purchases":
            data = purchase_report(db, start, end)
        elif kind == "inventory":
            data = inventory_report(db)
        elif kind == "expiry":
            data = expiry_batches(db, current_app.config["NEAR_EXPIRY_DAYS"], include_empty=False)
        elif kind == "lowstock":
            data = low_stock_medicines(db)
        else:
            raise ValidationError("Unknown report type.")
    except ValidationError as exc:
        error = str(exc)
    return render_template("reports.html", kind=kind, period=period, start=start, end=end, data=data, error=error)


@bp.route("/inventory/history")
@permission_required("view_reports")
def inventory_history():
    rows = get_db().execute(
        "SELECT t.*, b.batch_no, m.name AS medicine, u.full_name FROM inventory_transactions t "
        "JOIN batches b ON b.id=t.batch_id JOIN medicines m ON m.id=b.medicine_id LEFT JOIN users u ON u.id=t.user_id "
        "ORDER BY t.id DESC LIMIT 300").fetchall()
    return render_template("inventory_history.html", rows=rows)
