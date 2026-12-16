"""Dashboard, reports, inventory history."""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from .auth import login_required, permission_required
from .db import get_db
from . import exports
from .services import (
    EXPORT_ROW_LIMIT, ValidationError, dashboard_stats, expiry_batches, export_batches, export_inventory,
    export_purchase_lines, export_purchases, export_sales_invoices, export_sales_lines, inventory_report, log_activity,
    low_stock_medicines, parse_date, profit_by_day, profit_by_medicine, purchase_report, purchase_spend, sales_report,
)

bp = Blueprint("reports", __name__)


@bp.route("/dashboard")
@login_required
def dashboard():
    stats = dashboard_stats(get_db(), current_app.config["NEAR_EXPIRY_DAYS"])
    top = max([v for _, v in stats["chart"]] + [1])
    hour = datetime.now().hour
    greeting = "Good morning" if hour < 12 else "Good afternoon" if hour < 18 else "Good evening"
    charts = {
        "currency": current_app.config["CURRENCY_SYMBOL"],
        "category": [{"label": c["label"], "value": round(c["value"] / 100, 2)} for c in stats["category_breakdown"]],
        "top": stats["top_medicines"],
        "trend": [{"label": m["label"], "value": round(m["value"] / 100, 2)} for m in stats["monthly_trend"]],
    }
    return render_template("dashboard.html", s=stats, chart_max=top, greeting=greeting, charts=charts,
                           month_start=date.today().replace(day=1).isoformat(), today=date.today().isoformat())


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
    db = get_db()
    return render_template("reports.html", kind=kind, period=period, start=start, end=end, data=data, error=error,
                           categories=db.execute("SELECT id, name FROM categories ORDER BY name").fetchall(),
                           suppliers=db.execute("SELECT id, name FROM suppliers WHERE is_active=1 ORDER BY name").fetchall(),
                           category=request.args.get("category", ""), supplier=request.args.get("supplier", ""))


@bp.route("/inventory/history")
@permission_required("view_reports")
def inventory_history():
    rows = get_db().execute(
        "SELECT t.*, b.batch_no, m.name AS medicine, u.full_name FROM inventory_transactions t "
        "JOIN batches b ON b.id=t.batch_id JOIN medicines m ON m.id=b.medicine_id LEFT JOIN users u ON u.id=t.user_id "
        "ORDER BY t.id DESC LIMIT 300").fetchall()
    return render_template("inventory_history.html", rows=rows)


# ------------------------------------------------------------------------------------------ Excel exports
def _range_from_args():
    today = date.today()
    start = parse_date(request.args.get("start_date") or (today - timedelta(days=30)).isoformat(), "Start date")
    end = parse_date(request.args.get("end_date") or today.isoformat(), "End date")
    if start > end:
        raise ValidationError("Start date must not be after end date.")
    if (end - start).days > 3660:
        raise ValidationError("Choose a range of at most 10 years.")
    return start.isoformat(), end.isoformat()


def _optional_id(name):
    raw = (request.args.get(name) or "").strip()
    if not raw:
        return None
    if not raw.isdigit() or int(raw) > 10**9:
        raise ValidationError(f"Invalid {name}.")
    return int(raw)


def _name_of(db, table, row_id):
    if row_id is None:
        return None
    row = db.execute(f"SELECT name FROM {table} WHERE id=?", (row_id,)).fetchone()  # table is a constant below
    if row is None:
        raise ValidationError("Unknown filter value.")
    return row["name"]


@bp.route("/reports/export/<kind>")
@permission_required("export_reports")
def export_report(kind):
    """Downloads an .xlsx. Filters: start_date, end_date (YYYY-MM-DD), category (id), supplier (id)."""
    if kind not in ("sales", "inventory", "purchases", "profit-loss"):
        abort(404)
    db, user = get_db(), g.user["full_name"]
    back = request.referrer or url_for("reports.reports")
    try:
        filters = {k: v for k, v in request.args.items() if k in ("start_date", "end_date", "category", "supplier") and v}
        if kind == "sales":
            start, end = _range_from_args()
            cat = _optional_id("category")
            invoices = export_sales_invoices(db, start, end)
            lines = export_sales_lines(db, start, end, cat)
            wb = exports.sales_workbook(invoices, lines, start, end, user, _name_of(db, "categories", cat))
            count = len(lines)
        elif kind == "purchases":
            start, end = _range_from_args()
            sup = _optional_id("supplier")
            rows = export_purchases(db, start, end, sup)
            wb = exports.purchases_workbook(rows, export_purchase_lines(db, start, end, sup), start, end, user,
                                            _name_of(db, "suppliers", sup))
            count = len(rows)
        elif kind == "inventory":
            cat = _optional_id("category")
            meds = export_inventory(db, cat)
            wb = exports.inventory_workbook(meds, export_batches(db, cat), user, date.today(),
                                            current_app.config["NEAR_EXPIRY_DAYS"], _name_of(db, "categories", cat))
            count = len(meds)
        else:
            start, end = _range_from_args()
            wb = exports.profit_loss_workbook(profit_by_day(db, start, end), profit_by_medicine(db, start, end),
                                              purchase_spend(db, start, end), start, end, user)
            count = 0
        if count >= EXPORT_ROW_LIMIT:
            raise ValidationError(f"Too many rows (limit {EXPORT_ROW_LIMIT}). Please narrow the date range.")
    except ValidationError as exc:
        flash(str(exc), "error")
        return redirect(back)
    log_activity(db, g.user["id"], "REPORT_EXPORTED",
                 f"{kind} " + " ".join(f"{k}={v}" for k, v in sorted(filters.items()))[:300], request.remote_addr)
    return exports.send_workbook(wb, kind)
