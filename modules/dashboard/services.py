import sqlite3
from datetime import date, timedelta
from typing import Dict, List, Optional


def get_low_stock_alerts(conn: sqlite3.Connection, today_iso: Optional[str] = None) -> List[Dict]:
    today = today_iso or date.today().isoformat()
    rows = conn.execute(
        '''
        SELECT
            m.id, m.name, m.brand, m.strength, m.min_stock,
            c.name AS category_name,
            COALESCE(SUM(CASE WHEN b.expiry_date >= ? THEN b.quantity ELSE 0 END), 0) AS valid_stock
        FROM medicines m
        JOIN categories c ON c.id = m.category_id
        LEFT JOIN batches b ON b.medicine_id = m.id
        GROUP BY m.id
        HAVING valid_stock < m.min_stock
        ORDER BY (m.min_stock - valid_stock) DESC, m.name ASC
        ''',
        (today,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_near_expiry_alerts(
    conn: sqlite3.Connection,
    days: int = 30,
    today_iso: Optional[str] = None,
) -> List[Dict]:
    today_dt = date.fromisoformat(today_iso) if today_iso else date.today()
    cutoff_iso = (today_dt + timedelta(days=days)).isoformat()
    today_str = today_dt.isoformat()
    rows = conn.execute(
        '''
        SELECT
            b.id, b.batch_no, b.quantity, b.expiry_date, b.selling_price,
            m.id AS medicine_id, m.name AS medicine_name, m.brand, m.strength
        FROM batches b
        JOIN medicines m ON m.id = b.medicine_id
        WHERE b.quantity > 0 AND b.expiry_date >= ? AND b.expiry_date <= ?
        ORDER BY b.expiry_date ASC
        ''',
        (today_str, cutoff_iso),
    ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["days_left"] = (date.fromisoformat(item["expiry_date"]) - today_dt).days
        result.append(item)
    return result


def get_expired_batch_alerts(conn: sqlite3.Connection, today_iso: Optional[str] = None) -> List[Dict]:
    today_str = today_iso or date.today().isoformat()
    rows = conn.execute(
        '''
        SELECT
            b.id, b.batch_no, b.quantity, b.expiry_date, b.purchase_price,
            m.id AS medicine_id, m.name AS medicine_name, m.brand, m.strength
        FROM batches b
        JOIN medicines m ON m.id = b.medicine_id
        WHERE b.quantity > 0 AND b.expiry_date < ?
        ORDER BY b.expiry_date ASC
        ''',
        (today_str,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_dashboard_summary(
    conn: sqlite3.Connection,
    near_expiry_days: int = 30,
    today_iso: Optional[str] = None,
) -> Dict:
    today_str = today_iso or date.today().isoformat()
    total_medicines = conn.execute("SELECT COUNT(*) AS cnt FROM medicines").fetchone()["cnt"]
    total_valid_units = conn.execute(
        "SELECT COALESCE(SUM(quantity), 0) AS qty FROM batches WHERE expiry_date >= ?",
        (today_str,),
    ).fetchone()["qty"]
    today_sales = conn.execute(
        "SELECT COUNT(*) AS cnt, COALESCE(SUM(total), 0) AS revenue FROM sales WHERE substr(date, 1, 10) = ?",
        (today_str,),
    ).fetchone()

    low_stock = get_low_stock_alerts(conn, today_iso=today_str)
    near_expiry = get_near_expiry_alerts(conn, days=near_expiry_days, today_iso=today_str)
    expired_batches = get_expired_batch_alerts(conn, today_iso=today_str)

    return {
        "total_medicines": total_medicines,
        "total_valid_units": total_valid_units,
        "today_sales_count": today_sales["cnt"],
        "today_revenue": round(float(today_sales["revenue"]), 2),
        "low_stock_alerts": low_stock,
        "near_expiry_alerts": near_expiry,
        "expired_batch_alerts": expired_batches,
        "near_expiry_days": near_expiry_days,
    }
