import sqlite3
from datetime import date
from typing import Dict, List, Optional


def _validate_iso_date(date_str: str) -> str:
    date_str = (date_str or "").strip()
    try:
        date.fromisoformat(date_str)
    except ValueError:
        raise ValueError("Expiry date must be a valid date in YYYY-MM-DD format.")
    return date_str


# ---- Categories ----
def list_categories(conn: sqlite3.Connection) -> List[Dict]:
    rows = conn.execute(
        '''
        SELECT c.id, c.name, COUNT(m.id) AS medicine_count
        FROM categories c
        LEFT JOIN medicines m ON m.category_id = c.id
        GROUP BY c.id
        ORDER BY c.name ASC
        '''
    ).fetchall()
    return [dict(r) for r in rows]


def create_category(conn: sqlite3.Connection, name: str) -> int:
    name = (name or "").strip()
    if not name:
        raise ValueError("Category name is required.")
    try:
        cur = conn.execute("INSERT INTO categories (name) VALUES (?)", (name,))
        conn.commit()
        return cur.lastrowid
    except sqlite3.IntegrityError:
        conn.rollback()
        raise ValueError(f"Category '{name}' already exists.")


def update_category(conn: sqlite3.Connection, category_id: int, name: str) -> None:
    name = (name or "").strip()
    if not name:
        raise ValueError("Category name is required.")
    try:
        cur = conn.execute("UPDATE categories SET name = ? WHERE id = ?", (name, category_id))
        if cur.rowcount == 0:
            raise ValueError("Category not found.")
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        raise ValueError(f"Category '{name}' already exists.")


def delete_category(conn: sqlite3.Connection, category_id: int) -> None:
    try:
        cur = conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))
        if cur.rowcount == 0:
            raise ValueError("Category not found.")
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        raise ValueError("Cannot delete category while medicines are assigned to it.")


# ---- Medicines ----
def list_medicines(
    conn: sqlite3.Connection,
    search: str = "",
    category_id: Optional[int] = None,
    today_iso: Optional[str] = None,
) -> List[Dict]:
    today = today_iso or date.today().isoformat()
    params: List = [today, today]
    where_clauses = []
    if search and search.strip():
        like = f"%{search.strip()}%"
        where_clauses.append("(m.name LIKE ? OR m.brand LIKE ? OR m.strength LIKE ? OR c.name LIKE ?)")
        params.extend([like, like, like, like])
    if category_id:
        where_clauses.append("m.category_id = ?")
        params.append(category_id)

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    sql = f'''
        SELECT
            m.id, m.name, m.brand, m.strength, m.category_id, m.min_stock,
            c.name AS category_name,
            COALESCE(SUM(CASE WHEN b.expiry_date >= ? THEN b.quantity ELSE 0 END), 0) AS valid_stock,
            COALESCE(SUM(CASE WHEN b.expiry_date < ? THEN b.quantity ELSE 0 END), 0) AS expired_stock
        FROM medicines m
        JOIN categories c ON c.id = m.category_id
        LEFT JOIN batches b ON b.medicine_id = m.id
        {where_sql}
        GROUP BY m.id
        ORDER BY m.name ASC
    '''
    rows = conn.execute(sql, params).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["is_low_stock"] = item["valid_stock"] < item["min_stock"]
        result.append(item)
    return result


def get_medicine(conn: sqlite3.Connection, medicine_id: int) -> Optional[Dict]:
    row = conn.execute(
        '''
        SELECT m.*, c.name AS category_name
        FROM medicines m
        JOIN categories c ON c.id = m.category_id
        WHERE m.id = ?
        ''',
        (medicine_id,),
    ).fetchone()
    return dict(row) if row else None


def create_medicine(
    conn: sqlite3.Connection,
    name: str,
    brand: str,
    strength: str,
    category_id: int,
    min_stock: int = 10,
) -> int:
    name = (name or "").strip()
    brand = (brand or "").strip()
    strength = (strength or "").strip()
    if not name or not brand or not strength:
        raise ValueError("Medicine name, brand, and strength are required.")
    if min_stock < 0:
        raise ValueError("Minimum stock cannot be negative.")
    cat = conn.execute("SELECT id FROM categories WHERE id = ?", (category_id,)).fetchone()
    if not cat:
        raise ValueError("Selected category does not exist.")
    cur = conn.execute(
        '''
        INSERT INTO medicines (name, brand, strength, category_id, min_stock)
        VALUES (?, ?, ?, ?, ?)
        ''',
        (name, brand, strength, category_id, min_stock),
    )
    conn.commit()
    return cur.lastrowid


def update_medicine(
    conn: sqlite3.Connection,
    medicine_id: int,
    name: str,
    brand: str,
    strength: str,
    category_id: int,
    min_stock: int,
) -> None:
    name = (name or "").strip()
    brand = (brand or "").strip()
    strength = (strength or "").strip()
    if not name or not brand or not strength:
        raise ValueError("Medicine name, brand, and strength are required.")
    if min_stock < 0:
        raise ValueError("Minimum stock cannot be negative.")
    cur = conn.execute(
        '''
        UPDATE medicines
        SET name = ?, brand = ?, strength = ?, category_id = ?, min_stock = ?
        WHERE id = ?
        ''',
        (name, brand, strength, category_id, min_stock, medicine_id),
    )
    if cur.rowcount == 0:
        raise ValueError("Medicine not found.")
    conn.commit()


def update_min_stock(conn: sqlite3.Connection, medicine_id: int, min_stock: int) -> None:
    if min_stock < 0:
        raise ValueError("Minimum stock cannot be negative.")
    cur = conn.execute("UPDATE medicines SET min_stock = ? WHERE id = ?", (min_stock, medicine_id))
    if cur.rowcount == 0:
        raise ValueError("Medicine not found.")
    conn.commit()


def delete_medicine(conn: sqlite3.Connection, medicine_id: int) -> None:
    try:
        cur = conn.execute("DELETE FROM medicines WHERE id = ?", (medicine_id,))
        if cur.rowcount == 0:
            raise ValueError("Medicine not found.")
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        raise ValueError("Cannot delete medicine because batches exist for it.")


def total_valid_stock(conn: sqlite3.Connection, medicine_id: int, today_iso: Optional[str] = None) -> int:
    today = today_iso or date.today().isoformat()
    row = conn.execute(
        '''
        SELECT COALESCE(SUM(quantity), 0) AS total
        FROM batches
        WHERE medicine_id = ? AND expiry_date >= ? AND quantity > 0
        ''',
        (medicine_id, today),
    ).fetchone()
    return int(row["total"])


# ---- Batches ----
def list_batches(
    conn: sqlite3.Connection,
    medicine_id: Optional[int] = None,
    today_iso: Optional[str] = None,
    near_expiry_days: int = 30,
) -> List[Dict]:
    today = date.fromisoformat(today_iso) if today_iso else date.today()
    params = []
    where_sql = ""
    if medicine_id:
        where_sql = "WHERE b.medicine_id = ?"
        params.append(medicine_id)
    rows = conn.execute(
        f'''
        SELECT
            b.*,
            m.name AS medicine_name, m.brand, m.strength
        FROM batches b
        JOIN medicines m ON m.id = b.medicine_id
        {where_sql}
        ORDER BY b.expiry_date ASC, b.id ASC
        ''',
        params,
    ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        exp = date.fromisoformat(item["expiry_date"])
        days_left = (exp - today).days
        item["days_left"] = days_left
        item["is_expired"] = days_left < 0
        item["is_near_expiry"] = 0 <= days_left <= near_expiry_days
        result.append(item)
    return result


def create_batch(
    conn: sqlite3.Connection,
    medicine_id: int,
    batch_no: str,
    quantity: int,
    expiry_date: str,
    purchase_price: float,
    selling_price: float,
) -> int:
    batch_no = (batch_no or "").strip()
    if not batch_no:
        raise ValueError("Batch number is required.")
    expiry_date = _validate_iso_date(expiry_date)
    if quantity < 0:
        raise ValueError("Quantity cannot be negative.")
    if purchase_price < 0 or selling_price < 0:
        raise ValueError("Prices cannot be negative.")
    med = conn.execute("SELECT id FROM medicines WHERE id = ?", (medicine_id,)).fetchone()
    if not med:
        raise ValueError("Selected medicine does not exist.")
    try:
        cur = conn.execute(
            '''
            INSERT INTO batches (medicine_id, batch_no, quantity, expiry_date, purchase_price, selling_price)
            VALUES (?, ?, ?, ?, ?, ?)
            ''',
            (medicine_id, batch_no, quantity, expiry_date, purchase_price, selling_price),
        )
        conn.commit()
        return cur.lastrowid
    except sqlite3.IntegrityError:
        conn.rollback()
        raise ValueError(f"Batch '{batch_no}' already exists for this medicine.")


def update_batch(
    conn: sqlite3.Connection,
    batch_id: int,
    batch_no: str,
    quantity: int,
    expiry_date: str,
    purchase_price: float,
    selling_price: float,
) -> None:
    batch_no = (batch_no or "").strip()
    if not batch_no:
        raise ValueError("Batch number is required.")
    expiry_date = _validate_iso_date(expiry_date)
    if quantity < 0:
        raise ValueError("Quantity cannot be negative.")
    if purchase_price < 0 or selling_price < 0:
        raise ValueError("Prices cannot be negative.")
    try:
        cur = conn.execute(
            '''
            UPDATE batches
            SET batch_no = ?, quantity = ?, expiry_date = ?, purchase_price = ?, selling_price = ?
            WHERE id = ?
            ''',
            (batch_no, quantity, expiry_date, purchase_price, selling_price, batch_id),
        )
        if cur.rowcount == 0:
            raise ValueError("Batch not found.")
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        raise ValueError(f"Batch '{batch_no}' already exists for this medicine.")
