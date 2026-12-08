import sqlite3
from datetime import date
from typing import Dict, List, Optional


class PurchaseValidationError(ValueError):
    '''Raised when supplier or purchase input fails business validation.'''


def _validate_iso_date(date_str: str, field_name: str = "Date") -> str:
    date_str = (date_str or "").strip()
    try:
        date.fromisoformat(date_str)
    except ValueError:
        raise PurchaseValidationError(f"{field_name} must be in YYYY-MM-DD format.")
    return date_str


# ---- Supplier Management ----
def list_suppliers(conn: sqlite3.Connection, search: str = "") -> List[Dict]:
    q = (search or "").strip()
    params: List = []
    where_sql = ""
    if q:
        like = f"%{q}%"
        where_sql = "WHERE s.name LIKE ? OR s.phone LIKE ? OR s.address LIKE ?"
        params.extend([like, like, like])

    rows = conn.execute(
        f'''
        SELECT
            s.id, s.name, s.phone, s.address,
            COUNT(p.id) AS purchase_count,
            COALESCE(SUM(p.total_cost), 0) AS total_purchased
        FROM suppliers s
        LEFT JOIN purchases p ON p.supplier_id = s.id
        {where_sql}
        GROUP BY s.id
        ORDER BY s.name ASC
        ''',
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def get_supplier(conn: sqlite3.Connection, supplier_id: int) -> Optional[Dict]:
    row = conn.execute(
        "SELECT id, name, phone, address FROM suppliers WHERE id = ?",
        (supplier_id,),
    ).fetchone()
    return dict(row) if row else None


def create_supplier(conn: sqlite3.Connection, name: str, phone: str, address: str) -> int:
    name = (name or "").strip()
    phone = (phone or "").strip()
    address = (address or "").strip()
    if not name or not phone or not address:
        raise PurchaseValidationError("Supplier name, phone, and address are required.")
    cur = conn.execute(
        "INSERT INTO suppliers (name, phone, address) VALUES (?, ?, ?)",
        (name, phone, address),
    )
    conn.commit()
    return cur.lastrowid


def update_supplier(conn: sqlite3.Connection, supplier_id: int, name: str, phone: str, address: str) -> None:
    name = (name or "").strip()
    phone = (phone or "").strip()
    address = (address or "").strip()
    if not name or not phone or not address:
        raise PurchaseValidationError("Supplier name, phone, and address are required.")
    cur = conn.execute(
        "UPDATE suppliers SET name = ?, phone = ?, address = ? WHERE id = ?",
        (name, phone, address, supplier_id),
    )
    if cur.rowcount == 0:
        raise PurchaseValidationError("Supplier not found.")
    conn.commit()


def delete_supplier(conn: sqlite3.Connection, supplier_id: int) -> None:
    try:
        cur = conn.execute("DELETE FROM suppliers WHERE id = ?", (supplier_id,))
        if cur.rowcount == 0:
            raise PurchaseValidationError("Supplier not found.")
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        raise PurchaseValidationError("Cannot delete supplier because purchase records exist for this supplier.")


# ---- Purchase Management & Batch Stock Update ----
def list_medicines_for_purchase(conn: sqlite3.Connection) -> List[Dict]:
    rows = conn.execute(
        '''
        SELECT m.id, m.name, m.brand, m.strength, c.name AS category_name
        FROM medicines m
        JOIN categories c ON c.id = m.category_id
        ORDER BY m.name ASC
        '''
    ).fetchall()
    return [dict(r) for r in rows]


def record_purchase(
    conn: sqlite3.Connection,
    supplier_id: int,
    items: List[Dict],
    purchase_date: Optional[str] = None,
    created_by: Optional[int] = None,
) -> Dict:
    '''
    Record a multi-item purchase in one atomic SQLite transaction:
    - Validates supplier, date, and every purchase item.
    - Creates a new batch if (medicine_id, batch_no) does not exist,
      OR increases quantity and updates prices/expiry if the batch already exists.
    - Inserts into purchases and purchase_items.
    - Commits on success; rolls back completely on any error so stock never becomes inconsistent.
    '''
    if not items:
        raise PurchaseValidationError("At least one purchase item is required.")

    p_date = _validate_iso_date(purchase_date or date.today().isoformat(), "Purchase date")

    supplier = conn.execute("SELECT id, name FROM suppliers WHERE id = ?", (supplier_id,)).fetchone()
    if not supplier:
        raise PurchaseValidationError("Selected supplier does not exist.")

    normalized_items: List[Dict] = []
    total_cost = 0.0
    for idx, raw in enumerate(items, start=1):
        med_id = int(raw["medicine_id"])
        batch_no = (raw.get("batch_no") or "").strip()
        quantity = int(raw["quantity"])
        expiry_date = _validate_iso_date(raw.get("expiry_date", ""), f"Item #{idx} expiry date")
        unit_cost = float(raw["unit_cost"])
        selling_price = float(raw["selling_price"])

        if not batch_no:
            raise PurchaseValidationError(f"Item #{idx}: Batch number is required.")
        if quantity <= 0:
            raise PurchaseValidationError(f"Item #{idx}: Quantity must be greater than zero.")
        if unit_cost < 0 or selling_price < 0:
            raise PurchaseValidationError(f"Item #{idx}: Prices cannot be negative.")

        med = conn.execute("SELECT id, name FROM medicines WHERE id = ?", (med_id,)).fetchone()
        if not med:
            raise PurchaseValidationError(f"Item #{idx}: Medicine ID {med_id} does not exist.")

        line_cost = round(quantity * unit_cost, 2)
        total_cost = round(total_cost + line_cost, 2)
        normalized_items.append(
            {
                "medicine_id": med_id,
                "medicine_name": med["name"],
                "batch_no": batch_no,
                "quantity": quantity,
                "expiry_date": expiry_date,
                "unit_cost": unit_cost,
                "selling_price": selling_price,
                "line_cost": line_cost,
            }
        )

    prev_isolation = conn.isolation_level
    try:
        if conn.in_transaction:
            conn.commit()
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")

        cur = conn.execute(
            '''
            INSERT INTO purchases (supplier_id, date, total_cost, created_by)
            VALUES (?, ?, ?, ?)
            ''',
            (supplier_id, p_date, total_cost, created_by),
        )
        purchase_id = cur.lastrowid

        processed_items = []
        for item in normalized_items:
            existing_batch = conn.execute(
                "SELECT id, quantity FROM batches WHERE medicine_id = ? AND batch_no = ?",
                (item["medicine_id"], item["batch_no"]),
            ).fetchone()

            if existing_batch:
                batch_id = existing_batch["id"]
                conn.execute(
                    '''
                    UPDATE batches
                    SET quantity = quantity + ?,
                        expiry_date = ?,
                        purchase_price = ?,
                        selling_price = ?
                    WHERE id = ?
                    ''',
                    (
                        item["quantity"],
                        item["expiry_date"],
                        item["unit_cost"],
                        item["selling_price"],
                        batch_id,
                    ),
                )
                batch_action = "updated"
            else:
                b_cur = conn.execute(
                    '''
                    INSERT INTO batches (medicine_id, batch_no, quantity, expiry_date, purchase_price, selling_price)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ''',
                    (
                        item["medicine_id"],
                        item["batch_no"],
                        item["quantity"],
                        item["expiry_date"],
                        item["unit_cost"],
                        item["selling_price"],
                    ),
                )
                batch_id = b_cur.lastrowid
                batch_action = "created"

            conn.execute(
                '''
                INSERT INTO purchase_items (purchase_id, batch_id, quantity, unit_cost)
                VALUES (?, ?, ?, ?)
                ''',
                (purchase_id, batch_id, item["quantity"], item["unit_cost"]),
            )
            item_copy = dict(item)
            item_copy["batch_id"] = batch_id
            item_copy["batch_action"] = batch_action
            processed_items.append(item_copy)

        conn.execute("COMMIT")
        return {
            "purchase_id": purchase_id,
            "supplier_id": supplier_id,
            "supplier_name": supplier["name"],
            "date": p_date,
            "total_cost": total_cost,
            "items": processed_items,
        }
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.isolation_level = prev_isolation


def list_purchases(
    conn: sqlite3.Connection,
    supplier_id: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> List[Dict]:
    params: List = []
    where_clauses = []
    if supplier_id:
        where_clauses.append("p.supplier_id = ?")
        params.append(supplier_id)
    if start_date:
        where_clauses.append("p.date >= ?")
        params.append(start_date)
    if end_date:
        where_clauses.append("p.date <= ?")
        params.append(end_date)

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    rows = conn.execute(
        f'''
        SELECT
            p.id, p.date, p.total_cost,
            s.id AS supplier_id, s.name AS supplier_name,
            u.username AS recorded_by,
            COUNT(pi.id) AS item_count,
            COALESCE(SUM(pi.quantity), 0) AS total_units
        FROM purchases p
        JOIN suppliers s ON s.id = p.supplier_id
        LEFT JOIN users u ON u.id = p.created_by
        LEFT JOIN purchase_items pi ON pi.purchase_id = p.id
        {where_sql}
        GROUP BY p.id
        ORDER BY p.date DESC, p.id DESC
        ''',
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def get_purchase_detail(conn: sqlite3.Connection, purchase_id: int) -> Optional[Dict]:
    header = conn.execute(
        '''
        SELECT
            p.id, p.date, p.total_cost,
            s.name AS supplier_name, s.phone AS supplier_phone, s.address AS supplier_address,
            u.username AS recorded_by
        FROM purchases p
        JOIN suppliers s ON s.id = p.supplier_id
        LEFT JOIN users u ON u.id = p.created_by
        WHERE p.id = ?
        ''',
        (purchase_id,),
    ).fetchone()
    if not header:
        return None

    items = conn.execute(
        '''
        SELECT
            pi.id, pi.quantity, pi.unit_cost,
            ROUND(pi.quantity * pi.unit_cost, 2) AS line_cost,
            b.batch_no, b.expiry_date, b.selling_price, b.quantity AS current_batch_stock,
            m.name AS medicine_name, m.brand, m.strength
        FROM purchase_items pi
        JOIN batches b ON b.id = pi.batch_id
        JOIN medicines m ON m.id = b.medicine_id
        WHERE pi.purchase_id = ?
        ORDER BY pi.id ASC
        ''',
        (purchase_id,),
    ).fetchall()

    detail = dict(header)
    detail["items"] = [dict(i) for i in items]
    return detail


def get_purchase_summary(
    conn: sqlite3.Connection,
    supplier_id: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> Dict:
    """Return accurate purchase totals using optional history filters."""
    params = []
    where_clauses = []

    if supplier_id:
        where_clauses.append("p.supplier_id = ?")
        params.append(supplier_id)

    if start_date:
        where_clauses.append("p.date >= ?")
        params.append(start_date)

    if end_date:
        where_clauses.append("p.date <= ?")
        params.append(end_date)

    where_sql = (
        f"WHERE {' AND '.join(where_clauses)}"
        if where_clauses else ""
    )

    row = conn.execute(
        f"""
        SELECT
            COUNT(*) AS total_purchases,
            COALESCE(SUM(purchase_total), 0) AS total_cost,
            COALESCE(SUM(total_units), 0) AS total_units
        FROM (
            SELECT
                p.id,
                p.total_cost AS purchase_total,
                COALESCE(SUM(pi.quantity), 0) AS total_units
            FROM purchases p
            LEFT JOIN purchase_items pi
                ON pi.purchase_id = p.id
            {where_sql}
            GROUP BY p.id
        )
        """,
        params,
    ).fetchone()

    return {
        "total_purchases": row["total_purchases"],
        "total_cost": round(row["total_cost"], 2),
        "total_units": row["total_units"],
    }
