"""Business logic. Every important rule (stock, FEFO, expiry, money) is enforced HERE, on the server."""
import re
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

ROLES = ("admin", "manager", "staff")
MAX_QTY = 1_000_000
MAX_MONEY_CENTS = 10_000_000_00


class ValidationError(Exception):
    """A user-correctable problem. The message is safe to show to the user."""


# ---------------------------------------------------------------- validation helpers
def clean_text(value, field, max_len=120, required=True):
    value = re.sub(r"\s+", " ", (value or "")).strip()
    if any(ord(ch) < 32 for ch in value):
        raise ValidationError(f"{field} contains invalid characters.")
    if required and not value:
        raise ValidationError(f"{field} is required.")
    if len(value) > max_len:
        raise ValidationError(f"{field} must be at most {max_len} characters.")
    return value


def parse_int(value, field, min_v=0, max_v=MAX_QTY):
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValidationError(f"{field} must be a whole number.")
    if number < min_v or number > max_v:
        raise ValidationError(f"{field} must be between {min_v} and {max_v}.")
    return number


def parse_money(value, field="Amount", allow_zero=True):
    """'12.50' -> 1250 (paisa). Decimal based, never float."""
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValidationError(f"{field} must be a valid amount.")
    if not amount.is_finite() or amount < 0:
        raise ValidationError(f"{field} must not be negative.")
    cents = int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if cents > MAX_MONEY_CENTS:
        raise ValidationError(f"{field} is too large.")
    if cents == 0 and not allow_zero:
        raise ValidationError(f"{field} must be greater than zero.")
    return cents


def parse_date(value, field):
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ValidationError(f"{field} must be a valid date (YYYY-MM-DD).")


def validate_password(password):
    if len(password) < 8 or len(password) > 128:
        raise ValidationError("Password must be 8 to 128 characters long.")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise ValidationError("Password must contain at least one letter and one digit.")


def format_money(cents):
    return f"{Decimal(cents) / 100:,.2f}"


# ---------------------------------------------------------------- transactions / logging
@contextmanager
def transaction(conn):
    """BEGIN IMMEDIATE takes the write lock first, so concurrent sales are serialised safely."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def log_activity(conn, user_id, action, details="", ip=None):
    conn.execute(
        "INSERT INTO activity_logs (user_id, action, details, ip_address) VALUES (?,?,?,?)",
        (user_id, action, details[:500], ip),
    )


def _inv_tx(conn, batch_id, tx_type, qty, balance, ref_type, ref_id, user_id, note=None):
    conn.execute(
        "INSERT INTO inventory_transactions (batch_id, tx_type, quantity, balance_after, ref_type, ref_id, note, user_id) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (batch_id, tx_type, qty, balance, ref_type, ref_id, note, user_id),
    )


def _iso(d):
    return d.isoformat()


# ---------------------------------------------------------------- SALES (FEFO)
def create_sale(conn, user_id, items, discount_cents=0, customer_name="", today=None):
    """items: [{'medicine_id': int, 'quantity': int}, ...]. All-or-nothing."""
    today = _iso(today or date.today())
    customer_name = clean_text(customer_name, "Customer name", 80, required=False)
    if not isinstance(items, list) or not items:
        raise ValidationError("Add at least one medicine to the sale.")
    if len(items) > 100:
        raise ValidationError("Too many items in one sale.")

    wanted = {}
    for row in items:
        if not isinstance(row, dict):
            raise ValidationError("Invalid item.")
        mid = parse_int(row.get("medicine_id"), "Medicine", 1, 10**9)
        qty = parse_int(row.get("quantity"), "Quantity", 1, MAX_QTY)
        wanted[mid] = wanted.get(mid, 0) + qty

    with transaction(conn):
        allocations = []  # (batch row, qty)
        subtotal = 0
        for mid, qty in wanted.items():
            med = conn.execute("SELECT id, name, is_active FROM medicines WHERE id=?", (mid,)).fetchone()
            if med is None or not med["is_active"]:
                raise ValidationError("A selected medicine does not exist.")
            batches = conn.execute(
                "SELECT id, quantity, selling_price, purchase_price FROM batches "
                "WHERE medicine_id=? AND quantity>0 AND expiry_date>=? ORDER BY expiry_date, id",
                (mid, today),
            ).fetchall()
            available = sum(b["quantity"] for b in batches)
            if available < qty:
                raise ValidationError(
                    f"Not enough valid (non-expired) stock for {med['name']}: requested {qty}, available {available}."
                )
            left = qty
            for b in batches:
                if left == 0:
                    break
                take = min(left, b["quantity"])
                allocations.append((b, take, mid))
                subtotal += take * b["selling_price"]
                left -= take

        if discount_cents < 0 or discount_cents > subtotal:
            raise ValidationError("Discount must be between 0 and the subtotal.")
        total = subtotal - discount_cents

        temp_no = "TMP-" + uuid.uuid4().hex
        cur = conn.execute(
            "INSERT INTO sales (invoice_no, user_id, customer_name, subtotal, discount, total) VALUES (?,?,?,?,?,?)",
            (temp_no, user_id, customer_name or None, subtotal, discount_cents, total),
        )
        sale_id = cur.lastrowid
        invoice_no = f"INV-{datetime.now():%Y%m%d}-{sale_id:06d}"
        conn.execute("UPDATE sales SET invoice_no=? WHERE id=?", (invoice_no, sale_id))

        for b, take, _mid in allocations:
            upd = conn.execute(
                "UPDATE batches SET quantity = quantity - ? WHERE id=? AND quantity >= ?", (take, b["id"], take)
            )
            if upd.rowcount != 1:
                raise ValidationError("Stock changed while saving the sale. Please try again.")
            balance = conn.execute("SELECT quantity FROM batches WHERE id=?", (b["id"],)).fetchone()[0]
            conn.execute(
                "INSERT INTO sale_items (sale_id, batch_id, quantity, unit_price, unit_cost) VALUES (?,?,?,?,?)",
                (sale_id, b["id"], take, b["selling_price"], b["purchase_price"]),
            )
            _inv_tx(conn, b["id"], "SALE", take, balance, "sale", sale_id, user_id)
        log_activity(conn, user_id, "SALE_CREATED", f"{invoice_no} total={total}")
    return sale_id, invoice_no


# ---------------------------------------------------------------- PURCHASES
def create_purchase(conn, user_id, supplier_id, items, note="", today=None):
    """items: list of dicts with raw string values from the form."""
    today_d = today or date.today()
    note = clean_text(note, "Note", 200, required=False)
    if not items:
        raise ValidationError("Add at least one medicine to the purchase.")

    parsed = []
    for i, row in enumerate(items, start=1):
        tag = f"Row {i}"
        parsed.append(
            {
                "medicine_id": parse_int(row.get("medicine_id"), f"{tag}: medicine", 1, 10**9),
                "batch_no": clean_text(row.get("batch_no"), f"{tag}: batch number", 40),
                "expiry": parse_date(row.get("expiry_date"), f"{tag}: expiry date"),
                "qty": parse_int(row.get("quantity"), f"{tag}: quantity", 1, MAX_QTY),
                "cost": parse_money(row.get("unit_cost"), f"{tag}: unit cost"),
                "price": parse_money(row.get("selling_price"), f"{tag}: selling price"),
            }
        )
        if parsed[-1]["expiry"] <= today_d:
            raise ValidationError(f"{tag}: expiry date must be in the future.")

    with transaction(conn):
        sup = conn.execute("SELECT id, is_active FROM suppliers WHERE id=?", (supplier_id,)).fetchone()
        if sup is None or not sup["is_active"]:
            raise ValidationError("Please choose a valid supplier.")
        total = sum(p["qty"] * p["cost"] for p in parsed)
        cur = conn.execute(
            "INSERT INTO purchases (supplier_id, user_id, total_cost, note) VALUES (?,?,?,?)",
            (supplier_id, user_id, total, note or None),
        )
        purchase_id = cur.lastrowid
        for p in parsed:
            med = conn.execute("SELECT id, is_active FROM medicines WHERE id=?", (p["medicine_id"],)).fetchone()
            if med is None or not med["is_active"]:
                raise ValidationError("A selected medicine does not exist.")
            batch = conn.execute(
                "SELECT id, quantity, expiry_date FROM batches WHERE medicine_id=? AND batch_no=?",
                (p["medicine_id"], p["batch_no"]),
            ).fetchone()
            if batch:
                if batch["expiry_date"] != _iso(p["expiry"]):
                    raise ValidationError(
                        f"Batch {p['batch_no']} already exists with a different expiry date ({batch['expiry_date']})."
                    )
                conn.execute(
                    "UPDATE batches SET quantity = quantity + ?, purchase_price=?, selling_price=? WHERE id=?",
                    (p["qty"], p["cost"], p["price"], batch["id"]),
                )
                batch_id, balance = batch["id"], batch["quantity"] + p["qty"]
            else:
                c2 = conn.execute(
                    "INSERT INTO batches (medicine_id, batch_no, quantity, expiry_date, purchase_price, selling_price) "
                    "VALUES (?,?,?,?,?,?)",
                    (p["medicine_id"], p["batch_no"], p["qty"], _iso(p["expiry"]), p["cost"], p["price"]),
                )
                batch_id, balance = c2.lastrowid, p["qty"]
            conn.execute(
                "INSERT INTO purchase_items (purchase_id, batch_id, quantity, unit_cost) VALUES (?,?,?,?)",
                (purchase_id, batch_id, p["qty"], p["cost"]),
            )
            _inv_tx(conn, batch_id, "PURCHASE", p["qty"], balance, "purchase", purchase_id, user_id)
        log_activity(conn, user_id, "PURCHASE_CREATED", f"purchase #{purchase_id} total={total}")
    return purchase_id


# ---------------------------------------------------------------- BATCH / STOCK
def add_batch(conn, user_id, medicine_id, batch_no, expiry, qty, purchase_price, selling_price, today=None):
    batch_no = clean_text(batch_no, "Batch number", 40)
    expiry_d = parse_date(expiry, "Expiry date")
    if expiry_d <= (today or date.today()):
        raise ValidationError("Expiry date must be in the future.")
    qty = parse_int(qty, "Quantity", 0, MAX_QTY)
    pp = parse_money(purchase_price, "Purchase price")
    sp = parse_money(selling_price, "Selling price")
    with transaction(conn):
        if not conn.execute("SELECT 1 FROM medicines WHERE id=? AND is_active=1", (medicine_id,)).fetchone():
            raise ValidationError("Medicine not found.")
        if conn.execute("SELECT 1 FROM batches WHERE medicine_id=? AND batch_no=?", (medicine_id, batch_no)).fetchone():
            raise ValidationError("This batch number already exists for the medicine. Use stock-in to add quantity.")
        cur = conn.execute(
            "INSERT INTO batches (medicine_id, batch_no, quantity, expiry_date, purchase_price, selling_price) "
            "VALUES (?,?,?,?,?,?)",
            (medicine_id, batch_no, qty, _iso(expiry_d), pp, sp),
        )
        if qty > 0:
            _inv_tx(conn, cur.lastrowid, "ADJUST_IN", qty, qty, "batch", cur.lastrowid, user_id, "Opening stock")
        log_activity(conn, user_id, "BATCH_ADDED", f"medicine={medicine_id} batch={batch_no} qty={qty}")
    return cur.lastrowid


def update_batch(conn, user_id, batch_id, expiry, purchase_price, selling_price):
    expiry_d = parse_date(expiry, "Expiry date")
    pp = parse_money(purchase_price, "Purchase price")
    sp = parse_money(selling_price, "Selling price")
    with transaction(conn):
        upd = conn.execute(
            "UPDATE batches SET expiry_date=?, purchase_price=?, selling_price=? WHERE id=?",
            (_iso(expiry_d), pp, sp, batch_id),
        )
        if upd.rowcount != 1:
            raise ValidationError("Batch not found.")
        log_activity(conn, user_id, "BATCH_UPDATED", f"batch={batch_id} expiry={_iso(expiry_d)}")


def adjust_stock(conn, user_id, batch_id, direction, qty, reason):
    """Manual stock-in / stock-out with a mandatory reason. Never allows negative stock."""
    if direction not in ("in", "out"):
        raise ValidationError("Invalid stock operation.")
    qty = parse_int(qty, "Quantity", 1, MAX_QTY)
    reason = clean_text(reason, "Reason", 150)
    with transaction(conn):
        batch = conn.execute("SELECT id, quantity FROM batches WHERE id=?", (batch_id,)).fetchone()
        if batch is None:
            raise ValidationError("Batch not found.")
        if direction == "in":
            conn.execute("UPDATE batches SET quantity = quantity + ? WHERE id=?", (qty, batch_id))
            balance = batch["quantity"] + qty
        else:
            upd = conn.execute("UPDATE batches SET quantity = quantity - ? WHERE id=? AND quantity >= ?", (qty, batch_id, qty))
            if upd.rowcount != 1:
                raise ValidationError("Stock cannot go below zero.")
            balance = batch["quantity"] - qty
        _inv_tx(conn, batch_id, "ADJUST_IN" if direction == "in" else "ADJUST_OUT", qty, balance, "manual", None, user_id, reason)
        log_activity(conn, user_id, "STOCK_ADJUSTED", f"batch={batch_id} {direction} {qty}: {reason}")


# ---------------------------------------------------------------- QUERIES / ALERTS
MEDICINE_STOCK_SQL = """
SELECT m.*, c.name AS category,
  COALESCE((SELECT SUM(b.quantity) FROM batches b WHERE b.medicine_id=m.id AND b.expiry_date>=:today),0) AS valid_stock,
  COALESCE((SELECT SUM(b.quantity) FROM batches b WHERE b.medicine_id=m.id AND b.expiry_date<:today),0) AS expired_stock,
  (SELECT MIN(b.expiry_date) FROM batches b WHERE b.medicine_id=m.id AND b.quantity>0 AND b.expiry_date>=:today) AS next_expiry
FROM medicines m LEFT JOIN categories c ON c.id=m.category_id
WHERE m.is_active=1
"""


def low_stock_medicines(conn, today=None):
    rows = conn.execute(MEDICINE_STOCK_SQL + " ORDER BY m.name", {"today": _iso(today or date.today())}).fetchall()
    return [r for r in rows if r["valid_stock"] <= r["min_stock"]]


def expiry_batches(conn, near_days=30, today=None, include_empty=False):
    today = today or date.today()
    limit = _iso(today + timedelta(days=near_days))
    extra = "" if include_empty else "AND b.quantity>0"
    rows = conn.execute(
        "SELECT b.*, m.name AS medicine, m.strength, m.brand FROM batches b JOIN medicines m ON m.id=b.medicine_id "
        f"WHERE m.is_active=1 {extra} AND b.expiry_date<=? ORDER BY b.expiry_date",
        (limit,),
    ).fetchall()
    expired = [r for r in rows if r["expiry_date"] < _iso(today)]
    near = [r for r in rows if r["expiry_date"] >= _iso(today)]
    return expired, near


def dashboard_stats(conn, near_days=30, today=None):
    today = today or date.today()
    t = _iso(today)
    month_start = t[:8] + "01"
    one = lambda sql, *a: conn.execute(sql, a).fetchone()[0]
    expired, near = expiry_batches(conn, near_days, today)
    days = []
    for i in range(6, -1, -1):
        d = _iso(today - timedelta(days=i))
        days.append((d, one("SELECT COALESCE(SUM(total),0) FROM sales WHERE date(sale_date)=?", d)))
    return {
        "total_medicines": one("SELECT COUNT(*) FROM medicines WHERE is_active=1"),
        "total_sales": one("SELECT COUNT(*) FROM sales"),
        "total_revenue": one("SELECT COALESCE(SUM(total),0) FROM sales"),
        "today_revenue": one("SELECT COALESCE(SUM(total),0) FROM sales WHERE date(sale_date)=?", t),
        "month_revenue": one("SELECT COALESCE(SUM(total),0) FROM sales WHERE date(sale_date)>=?", month_start),
        "low_stock": low_stock_medicines(conn, today),
        "expired": expired,
        "near_expiry": near,
        "recent_sales": conn.execute(
            "SELECT s.*, u.full_name FROM sales s JOIN users u ON u.id=s.user_id ORDER BY s.id DESC LIMIT 8"
        ).fetchall(),
        "chart": days,
    }


# ---------------------------------------------------------------- REPORTS
_PERIOD_SQL = {"daily": "date({c})", "weekly": "strftime('%Y-W%W', {c})", "monthly": "strftime('%Y-%m', {c})"}


def sales_report(conn, period, start, end):
    if period not in _PERIOD_SQL:
        raise ValidationError("Invalid period.")
    key_s = _PERIOD_SQL[period].format(c="s.sale_date")
    rows = conn.execute(
        f"SELECT {key_s} AS period, COUNT(*) AS invoices, SUM(s.subtotal) AS subtotal, SUM(s.discount) AS discount, "
        "SUM(s.total) AS revenue FROM sales s WHERE date(s.sale_date) BETWEEN ? AND ? GROUP BY period ORDER BY period",
        (start, end),
    ).fetchall()
    profit = {
        r["period"]: r["gross"]
        for r in conn.execute(
            f"SELECT {key_s} AS period, SUM(si.quantity*(si.unit_price-si.unit_cost)) AS gross FROM sale_items si "
            "JOIN sales s ON s.id=si.sale_id WHERE date(s.sale_date) BETWEEN ? AND ? GROUP BY period",
            (start, end),
        )
    }
    out = []
    for r in rows:
        d = dict(r)
        d["est_profit"] = (profit.get(r["period"]) or 0) - (r["discount"] or 0)
        out.append(d)
    return out


def purchase_report(conn, start, end):
    return conn.execute(
        "SELECT p.id, p.purchase_date, s.name AS supplier, u.full_name AS recorded_by, p.total_cost, "
        "(SELECT COUNT(*) FROM purchase_items pi WHERE pi.purchase_id=p.id) AS lines "
        "FROM purchases p JOIN suppliers s ON s.id=p.supplier_id JOIN users u ON u.id=p.user_id "
        "WHERE date(p.purchase_date) BETWEEN ? AND ? ORDER BY p.id DESC",
        (start, end),
    ).fetchall()


def inventory_report(conn, today=None):
    t = _iso(today or date.today())
    return conn.execute(
        "SELECT m.name, m.strength, m.brand, m.min_stock, "
        "COALESCE(SUM(CASE WHEN b.expiry_date>=:t THEN b.quantity END),0) AS valid_stock, "
        "COALESCE(SUM(CASE WHEN b.expiry_date<:t THEN b.quantity END),0) AS expired_stock, "
        "COALESCE(SUM(CASE WHEN b.expiry_date>=:t THEN b.quantity*b.purchase_price END),0) AS stock_value "
        "FROM medicines m LEFT JOIN batches b ON b.medicine_id=m.id WHERE m.is_active=1 GROUP BY m.id ORDER BY m.name",
        {"t": t},
    ).fetchall()
