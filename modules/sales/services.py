import sqlite3
from datetime import date, datetime
from typing import Dict, List, Optional, Tuple


class SaleValidationError(ValueError):
    '''Raised when a sale violates expiry, stock, quantity, or discount rules.'''


def search_sellable_medicines(
    conn: sqlite3.Connection,
    query: str = "",
    today_iso: Optional[str] = None,
) -> List[Dict]:
    '''
    Search medicines with valid (non-expired, quantity > 0) stock.
    Returns total valid stock, earliest non-expired expiry date, and earliest-batch selling price.
    '''
    today = today_iso or date.today().isoformat()
    q = (query or "").strip()
    params: List = [today, today, today]
    where_sql = ""
    if q:
        like = f"%{q}%"
        where_sql = "WHERE (m.name LIKE ? OR m.brand LIKE ? OR m.strength LIKE ? OR c.name LIKE ?)"
        params.extend([like, like, like, like])

    rows = conn.execute(
        f'''
        SELECT
            m.id,
            m.name,
            m.brand,
            m.strength,
            c.name AS category_name,
            COALESCE(SUM(CASE WHEN b.expiry_date >= ? AND b.quantity > 0 THEN b.quantity ELSE 0 END), 0) AS valid_stock,
            MIN(CASE WHEN b.expiry_date >= ? AND b.quantity > 0 THEN b.expiry_date ELSE NULL END) AS earliest_expiry,
            (
                SELECT b2.selling_price
                FROM batches b2
                WHERE b2.medicine_id = m.id AND b2.expiry_date >= ? AND b2.quantity > 0
                ORDER BY b2.expiry_date ASC, b2.id ASC
                LIMIT 1
            ) AS unit_price
        FROM medicines m
        JOIN categories c ON c.id = m.category_id
        LEFT JOIN batches b ON b.medicine_id = m.id
        {where_sql}
        GROUP BY m.id
        ORDER BY m.name ASC
        ''',
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def get_valid_batches_fefo(
    conn: sqlite3.Connection,
    medicine_id: int,
    today_iso: Optional[str] = None,
) -> List[Dict]:
    '''
    Load only non-expired batches with quantity > 0 ordered by earliest expiry_date first (FEFO).
    '''
    today = today_iso or date.today().isoformat()
    rows = conn.execute(
        '''
        SELECT id, medicine_id, batch_no, quantity, expiry_date, purchase_price, selling_price
        FROM batches
        WHERE medicine_id = ? AND quantity > 0 AND expiry_date >= ?
        ORDER BY expiry_date ASC, id ASC
        ''',
        (medicine_id, today),
    ).fetchall()
    return [dict(r) for r in rows]


def allocate_fefo_batches(
    conn: sqlite3.Connection,
    medicine_id: int,
    requested_qty: int,
    today_iso: Optional[str] = None,
) -> List[Dict]:
    '''
    Validate expiry and available stock, then allocate quantity using FEFO.
    Raises SaleValidationError if medicine does not exist, all stock is expired, or valid stock < requested_qty.
    '''
    if requested_qty <= 0:
        raise SaleValidationError("Requested quantity must be greater than zero.")

    today = today_iso or date.today().isoformat()
    med = conn.execute(
        "SELECT id, name, strength FROM medicines WHERE id = ?",
        (medicine_id,),
    ).fetchone()
    if not med:
        raise SaleValidationError(f"Medicine ID {medicine_id} does not exist.")

    valid_batches = get_valid_batches_fefo(conn, medicine_id, today_iso=today)
    total_valid = sum(int(b["quantity"]) for b in valid_batches)

    if total_valid == 0:
        expired_qty = conn.execute(
            "SELECT COALESCE(SUM(quantity), 0) AS qty FROM batches WHERE medicine_id = ? AND expiry_date < ? AND quantity > 0",
            (medicine_id, today),
        ).fetchone()["qty"]
        if expired_qty > 0:
            raise SaleValidationError(
                f"Cannot sell '{med['name']} ({med['strength']})': available stock is expired and blocked from sale."
            )
        raise SaleValidationError(
            f"Cannot sell '{med['name']} ({med['strength']})': out of valid stock."
        )

    if total_valid < requested_qty:
        raise SaleValidationError(
            f"Insufficient valid stock for '{med['name']} ({med['strength']})': "
            f"requested {requested_qty}, available {total_valid}."
        )

    allocations: List[Dict] = []
    remaining = requested_qty
    for batch in valid_batches:
        if remaining <= 0:
            break
        take = min(int(batch["quantity"]), remaining)
        allocations.append(
            {
                "medicine_id": medicine_id,
                "medicine_name": med["name"],
                "strength": med["strength"],
                "batch_id": batch["id"],
                "batch_no": batch["batch_no"],
                "expiry_date": batch["expiry_date"],
                "quantity": take,
                "unit_price": float(batch["selling_price"]),
                "line_total": round(take * float(batch["selling_price"]), 2),
            }
        )
        remaining -= take

    return allocations


def calculate_bill(
    allocations: List[Dict],
    discount_value: float = 0.0,
    discount_type: str = "amount",
) -> Tuple[float, float, float]:
    '''
    Calculate (subtotal, discount_amount, final_total).
    discount_type: 'amount' (fixed currency) or 'percent' (0..100).
    '''
    subtotal = round(sum(item["quantity"] * item["unit_price"] for item in allocations), 2)
    if discount_value < 0:
        raise SaleValidationError("Discount cannot be negative.")

    if discount_type == "percent":
        if discount_value > 100:
            raise SaleValidationError("Percentage discount cannot exceed 100%.")
        discount_amount = round(subtotal * (discount_value / 100.0), 2)
    elif discount_type == "amount":
        discount_amount = round(float(discount_value), 2)
        if discount_amount > subtotal:
            raise SaleValidationError("Discount cannot exceed the subtotal.")
    else:
        raise SaleValidationError("Invalid discount type. Must be 'amount' or 'percent'.")

    final_total = round(subtotal - discount_amount, 2)
    return subtotal, discount_amount, final_total


def complete_sale(
    conn: sqlite3.Connection,
    user_id: int,
    items: List[Dict],
    discount_value: float = 0.0,
    discount_type: str = "amount",
    customer_name: str = "Walk-in Customer",
    today_iso: Optional[str] = None,
    sale_timestamp: Optional[str] = None,
) -> Dict:
    '''
    Complete a multi-medicine sale inside a single atomic SQLite transaction:
    1. Merge duplicate medicine rows in cart.
    2. Validate expiry & valid stock and compute FEFO allocations.
    3. Calculate subtotal, discount, and total.
    4. BEGIN IMMEDIATE -> INSERT sales -> INSERT sale_items -> UPDATE batches -> COMMIT.
    5. On any error -> ROLLBACK so stock is never partially reduced.
    '''
    if not items:
        raise SaleValidationError("At least one medicine item is required to complete a sale.")

    # Aggregate requested quantities by medicine_id so duplicate cart rows cannot bypass stock checks
    merged_requests: Dict[int, int] = {}
    for entry in items:
        med_id = int(entry["medicine_id"])
        qty = int(entry["quantity"])
        if qty <= 0:
            raise SaleValidationError("Quantity for every medicine must be greater than zero.")
        merged_requests[med_id] = merged_requests.get(med_id, 0) + qty

    today_str = today_iso or date.today().isoformat()
    ts = sale_timestamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    customer = (customer_name or "").strip() or "Walk-in Customer"

    prev_isolation = conn.isolation_level
    try:
        # Explicit transaction control
        if conn.in_transaction:
            conn.commit()
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")

        all_allocations: List[Dict] = []
        for med_id, total_qty in merged_requests.items():
            allocs = allocate_fefo_batches(conn, med_id, total_qty, today_iso=today_str)
            all_allocations.extend(allocs)

        subtotal, discount_amount, final_total = calculate_bill(
            all_allocations,
            discount_value=float(discount_value),
            discount_type=discount_type,
        )

        cur = conn.execute(
            '''
            INSERT INTO sales (user_id, date, subtotal, discount, total, customer_name)
            VALUES (?, ?, ?, ?, ?, ?)
            ''',
            (user_id, ts, subtotal, discount_amount, final_total, customer),
        )
        sale_id = cur.lastrowid

        for alloc in all_allocations:
            conn.execute(
                '''
                INSERT INTO sale_items (sale_id, batch_id, quantity, unit_price)
                VALUES (?, ?, ?, ?)
                ''',
                (sale_id, alloc["batch_id"], alloc["quantity"], alloc["unit_price"]),
            )
            updated = conn.execute(
                '''
                UPDATE batches
                SET quantity = quantity - ?
                WHERE id = ? AND quantity >= ? AND expiry_date >= ?
                ''',
                (alloc["quantity"], alloc["batch_id"], alloc["quantity"], today_str),
            )
            if updated.rowcount != 1:
                raise SaleValidationError(
                    f"Stock conflict detected while updating batch {alloc['batch_no']}."
                )

        conn.execute("COMMIT")
        return {
            "sale_id": sale_id,
            "date": ts,
            "customer_name": customer,
            "subtotal": subtotal,
            "discount": discount_amount,
            "total": final_total,
            "allocations": all_allocations,
        }
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.isolation_level = prev_isolation


def get_invoice(conn: sqlite3.Connection, sale_id: int) -> Optional[Dict]:
    sale = conn.execute(
        '''
        SELECT s.*, u.username AS staff_name
        FROM sales s
        JOIN users u ON u.id = s.user_id
        WHERE s.id = ?
        ''',
        (sale_id,),
    ).fetchone()
    if not sale:
        return None

    items = conn.execute(
        '''
        SELECT
            si.id,
            si.quantity,
            si.unit_price,
            ROUND(si.quantity * si.unit_price, 2) AS line_total,
            b.batch_no,
            b.expiry_date,
            m.name AS medicine_name,
            m.brand,
            m.strength
        FROM sale_items si
        JOIN batches b ON b.id = si.batch_id
        JOIN medicines m ON m.id = b.medicine_id
        WHERE si.sale_id = ?
        ORDER BY si.id ASC
        ''',
        (sale_id,),
    ).fetchall()

    invoice = dict(sale)
    invoice["items"] = [dict(i) for i in items]
    return invoice


def list_sales(
    conn: sqlite3.Connection,
    limit: int = 100,
    search: str = "",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> List[Dict]:
    # Return sales history with optional search and inclusive date filters.
    conditions = []
    params = []

    search = (search or "").strip()
    if search:
        like = f"%{search}%"
        conditions.append(
            "(CAST(s.id AS TEXT) LIKE ? "
            "OR LOWER(COALESCE(s.customer_name, '')) LIKE LOWER(?))"
        )
        params.extend([like, like])

    if start_date:
        try:
            start_date = date.fromisoformat(start_date).isoformat()
        except ValueError:
            raise ValueError("Start date must be a valid date (YYYY-MM-DD).")
        conditions.append("date(s.date) >= date(?)")
        params.append(start_date)

    if end_date:
        try:
            end_date = date.fromisoformat(end_date).isoformat()
        except ValueError:
            raise ValueError("End date must be a valid date (YYYY-MM-DD).")
        conditions.append("date(s.date) <= date(?)")
        params.append(end_date)

    if start_date and end_date and start_date > end_date:
        raise ValueError("Start date cannot be later than end date.")

    where_sql = ""
    if conditions:
        where_sql = "WHERE " + " AND ".join(conditions)

    rows = conn.execute(
        """
        SELECT
            s.id, s.date, s.customer_name, s.subtotal, s.discount, s.total,
            u.username AS staff_name,
            COUNT(si.id) AS line_count
        FROM sales s
        JOIN users u ON u.id = s.user_id
        LEFT JOIN sale_items si ON si.sale_id = s.id
        """ + where_sql + """
        GROUP BY s.id
        ORDER BY s.id DESC
        LIMIT ?
        """,
        (*params, limit),
    ).fetchall()

    return [dict(row) for row in rows]
