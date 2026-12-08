import sqlite3
from datetime import date, timedelta
from typing import Dict, List, Optional


def get_daily_sales_report(conn: sqlite3.Connection, report_date: Optional[str] = None) -> Dict:
    target = report_date or date.today().isoformat()
    sales_rows = conn.execute(
        '''
        SELECT s.id, s.date, s.customer_name, s.subtotal, s.discount, s.total, u.username AS staff_name
        FROM sales s
        JOIN users u ON u.id = s.user_id
        WHERE substr(s.date, 1, 10) = ?
        ORDER BY s.date DESC, s.id DESC
        ''',
        (target,),
    ).fetchall()

    profit_row = conn.execute(
        '''
        SELECT
            COALESCE(SUM(si.quantity * si.unit_price), 0) AS gross_sales,
            COALESCE(SUM(si.quantity * b.purchase_price), 0) AS total_cogs
        FROM sale_items si
        JOIN sales s ON s.id = si.sale_id
        JOIN batches b ON b.id = si.batch_id
        WHERE substr(s.date, 1, 10) = ?
        ''',
        (target,),
    ).fetchone()

    total_discount = sum(float(r["discount"]) for r in sales_rows)
    total_revenue = sum(float(r["total"]) for r in sales_rows)
    total_cogs = float(profit_row["total_cogs"])
    estimated_profit = round(total_revenue - total_cogs, 2)

    return {
        "date": target,
        "sales": [dict(r) for r in sales_rows],
        "sales_count": len(sales_rows),
        "total_discount": round(total_discount, 2),
        "total_revenue": round(total_revenue, 2),
        "total_cogs": round(total_cogs, 2),
        "estimated_profit": estimated_profit,
    }


def get_monthly_sales_report(conn: sqlite3.Connection, year_month: Optional[str] = None) -> Dict:
    ym = year_month or date.today().strftime("%Y-%m")
    daily_breakdown = conn.execute(
        '''
        SELECT
            substr(s.date, 1, 10) AS sale_day,
            COUNT(DISTINCT s.id) AS invoice_count,
            COALESCE(SUM(s.discount), 0) AS total_discount,
            COALESCE(SUM(s.total), 0) AS total_revenue
        FROM sales s
        WHERE substr(s.date, 1, 7) = ?
        GROUP BY sale_day
        ORDER BY sale_day ASC
        ''',
        (ym,),
    ).fetchall()

    profit_row = conn.execute(
        '''
        SELECT
            COALESCE(SUM(si.quantity * b.purchase_price), 0) AS total_cogs
        FROM sale_items si
        JOIN sales s ON s.id = si.sale_id
        JOIN batches b ON b.id = si.batch_id
        WHERE substr(s.date, 1, 7) = ?
        ''',
        (ym,),
    ).fetchone()

    total_revenue = sum(float(r["total_revenue"]) for r in daily_breakdown)
    total_discount = sum(float(r["total_discount"]) for r in daily_breakdown)
    total_invoices = sum(int(r["invoice_count"]) for r in daily_breakdown)
    total_cogs = float(profit_row["total_cogs"])
    estimated_profit = round(total_revenue - total_cogs, 2)

    return {
        "year_month": ym,
        "daily_breakdown": [dict(r) for r in daily_breakdown],
        "total_invoices": total_invoices,
        "total_discount": round(total_discount, 2),
        "total_revenue": round(total_revenue, 2),
        "total_cogs": round(total_cogs, 2),
        "estimated_profit": estimated_profit,
    }


def get_stock_and_expiry_report(
    conn: sqlite3.Connection,
    near_expiry_days: int = 30,
    today_iso: Optional[str] = None,
) -> Dict:
    today_dt = date.fromisoformat(today_iso) if today_iso else date.today()
    today_str = today_dt.isoformat()
    cutoff_str = (today_dt + timedelta(days=near_expiry_days)).isoformat()

    medicines = conn.execute(
        '''
        SELECT
            m.id, m.name, m.brand, m.strength, m.min_stock,
            c.name AS category_name,
            COALESCE(SUM(CASE WHEN b.expiry_date >= ? THEN b.quantity ELSE 0 END), 0) AS valid_stock,
            COALESCE(SUM(CASE WHEN b.expiry_date < ? THEN b.quantity ELSE 0 END), 0) AS expired_stock,
            COALESCE(SUM(CASE WHEN b.expiry_date >= ? THEN b.quantity * b.purchase_price ELSE 0 END), 0) AS stock_cost_value
        FROM medicines m
        JOIN categories c ON c.id = m.category_id
        LEFT JOIN batches b ON b.medicine_id = m.id
        GROUP BY m.id
        ORDER BY m.name ASC
        ''',
        (today_str, today_str, today_str),
    ).fetchall()

    stock_items = []
    low_stock_items = []
    for r in medicines:
        item = dict(r)
        item["is_low_stock"] = item["valid_stock"] < item["min_stock"]
        item["stock_cost_value"] = round(float(item["stock_cost_value"]), 2)
        stock_items.append(item)
        if item["is_low_stock"]:
            low_stock_items.append(item)

    expiring_batches = conn.execute(
        '''
        SELECT
            b.id, b.batch_no, b.quantity, b.expiry_date, b.purchase_price, b.selling_price,
            m.name AS medicine_name, m.brand, m.strength
        FROM batches b
        JOIN medicines m ON m.id = b.medicine_id
        WHERE b.quantity > 0 AND b.expiry_date <= ?
        ORDER BY b.expiry_date ASC
        ''',
        (cutoff_str,),
    ).fetchall()

    expiry_list = []
    for r in expiring_batches:
        item = dict(r)
        days_left = (date.fromisoformat(item["expiry_date"]) - today_dt).days
        item["days_left"] = days_left
        item["status"] = "Expired" if days_left < 0 else "Near Expiry"
        expiry_list.append(item)

    return {
        "as_of": today_str,
        "near_expiry_days": near_expiry_days,
        "stock_items": stock_items,
        "low_stock_items": low_stock_items,
        "expiry_items": expiry_list,
        "total_inventory_value": round(sum(i["stock_cost_value"] for i in stock_items), 2),
    }
