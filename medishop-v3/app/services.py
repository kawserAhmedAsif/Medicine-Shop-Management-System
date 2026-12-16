"""Business logic. Every important rule (stock, FEFO, expiry, money) is enforced HERE, on the server."""
import re
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import has_request_context, request

ROLES = ("super_admin", "admin", "manager", "staff", "customer")
PAYMENT_METHODS = ("cash", "card", "mobile")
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


_COMMON_PASSWORDS = {
    "password", "password1", "password123", "passw0rd", "qwerty123", "letmein123", "welcome123", "admin123",
    "abc12345", "iloveyou1", "medishop123", "pharmacy123",
}


def validate_password(password, username=None):
    """Complexity policy: 10-128 chars, upper + lower + digit + symbol, not trivially guessable."""
    if len(password) < 10 or len(password) > 128:
        raise ValidationError("Password must be 10 to 128 characters long.")
    if not (re.search(r"[a-z]", password) and re.search(r"[A-Z]", password)
            and re.search(r"\d", password) and re.search(r"[^A-Za-z0-9]", password)):
        raise ValidationError("Password must contain an upper-case letter, a lower-case letter, a digit and a symbol.")
    low = password.lower()
    if low in _COMMON_PASSWORDS or re.search(r"(.)\1{3,}", password):
        raise ValidationError("Password is too easy to guess. Choose something less predictable.")
    if username and len(username) >= 3 and username.lower() in low:
        raise ValidationError("Password must not contain your username.")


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
    """Audit trail. The client IP is taken from the current request when not passed explicitly."""
    if ip is None and has_request_context():
        ip = request.remote_addr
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
APPROVAL_MINUTES = 30


def _parse_cart(items):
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
    return wanted


def _allocate(conn, wanted, today):
    """FEFO allocation. Returns (allocations, subtotal, lines, meds). Never touches expired or insufficient stock."""
    allocations, lines, meds, subtotal = [], [], {}, 0
    for mid, qty in wanted.items():
        med = conn.execute("SELECT id, name, is_active, category_id, rx_required FROM medicines WHERE id=?", (mid,)).fetchone()
        if med is None or not med["is_active"]:
            raise ValidationError("A selected medicine does not exist.")
        meds[mid] = med
        batches = conn.execute(
            "SELECT id, quantity, selling_price, purchase_price FROM batches "
            "WHERE medicine_id=? AND quantity>0 AND expiry_date>=? ORDER BY expiry_date, id", (mid, today)).fetchall()
        available = sum(b["quantity"] for b in batches)
        if available < qty:
            raise ValidationError(
                f"Not enough valid (non-expired) stock for {med['name']}: requested {qty}, available {available}.")
        left, amount = qty, 0
        for b in batches:
            if left == 0:
                break
            take = min(left, b["quantity"])
            allocations.append((b, take, mid))
            amount += take * b["selling_price"]
            left -= take
        subtotal += amount
        lines.append({"medicine_id": mid, "category_id": med["category_id"], "amount": amount})
    return allocations, subtotal, lines, meds


def _verified_approval(conn, approval_id, user_id, customer_id, requested_bp, wanted):
    from .discount_engine import cart_hash
    if not approval_id:
        return None
    row = conn.execute("SELECT * FROM discount_approvals WHERE id=?", (approval_id,)).fetchone()
    if (row is None or row["status"] != "approved" or row["requested_by"] != user_id
            or row["cart_hash"] != cart_hash(wanted, customer_id, requested_bp or 0) or row["requested_bp"] != (requested_bp or 0)):
        raise ValidationError("This discount approval is not valid for this sale (it may have been used, rejected or the cart changed).")
    if datetime.now() - datetime.fromisoformat(row["decided_at"]) > timedelta(minutes=APPROVAL_MINUTES):
        raise ValidationError("This discount approval has expired. Please request it again.")
    return row


def _load_customer(conn, customer_id):
    if not customer_id:
        return None
    row = conn.execute("SELECT * FROM customers WHERE id=?", (customer_id,)).fetchone()
    if row is None or row["status"] != "active":
        raise ValidationError("Customer not found or inactive.")
    return row


def preview_sale(conn, seller_role, user_id, items, customer_id=None, discount_pct_bp=None, approval_id=None, today=None,
                 tax_percent=Decimal("0")):
    """Read-only calculation shown in the POS. Uses exactly the same rules as create_sale()."""
    from .discount_engine import DiscountError, resolve
    today = _iso(today or date.today())
    wanted = _parse_cart(items)
    _alloc, subtotal, lines, _meds = _allocate(conn, wanted, today)
    customer = _load_customer(conn, customer_id)
    try:
        approval = _verified_approval(conn, approval_id, user_id, customer_id, discount_pct_bp, wanted)
        res = resolve(conn, seller_role, lines, customer, discount_pct_bp, approval, today)
    except DiscountError as exc:
        from .discount_engine import seller_authority_bp
        return {"subtotal": subtotal, "error": str(exc), "needs_approval": exc.needs_approval, "requested_bp": exc.requested_bp,
                "authority_bp": seller_authority_bp(conn, seller_role, today)}
    taxable = subtotal - res["total"]
    tax = int((Decimal(taxable) * Decimal(tax_percent) / 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    res.update({"tax": tax, "total_payable": taxable + tax, "cart_hash": None})
    res.pop("lines")
    return res


def create_sale(conn, user_id, items, discount_cents=0, customer_name="", today=None, payment_method="cash",
                tax_percent=Decimal("0"), *, seller_role=None, customer_id=None, discount_pct_bp=None, approval_id=None,
                rx_confirmed=False):
    """items: [{'medicine_id': int, 'quantity': int}, ...]. All-or-nothing.

    Web/API callers MUST pass seller_role: the discount is then computed and validated by the discount engine and any
    amount passed in discount_cents is refused. Without seller_role (internal/legacy callers such as tests and scripts)
    discount_cents is accepted as before. tax_percent is applied to (subtotal - discount); the server decides it."""
    from .discount_engine import DiscountError, resolve
    if payment_method not in PAYMENT_METHODS:
        raise ValidationError("Choose a valid payment method.")
    today = _iso(today or date.today())
    customer_name = clean_text(customer_name, "Customer name", 80, required=False)
    wanted = _parse_cart(items)
    engine = seller_role is not None
    if engine and discount_cents:
        raise ValidationError("Discount amounts cannot be submitted; request a discount percentage instead.")

    with transaction(conn):
        allocations, subtotal, lines, meds = _allocate(conn, wanted, today)
        needs_rx = [m["name"] for m in meds.values() if m["rx_required"]]
        if needs_rx and not rx_confirmed:
            raise ValidationError("Prescription required for: " + ", ".join(needs_rx) + ". Confirm the prescription was checked.")

        info, approval = None, None
        customer = _load_customer(conn, customer_id)
        if customer is not None:
            customer_name = customer["full_name"]
        if engine:
            approval = _verified_approval(conn, approval_id, user_id, customer_id, discount_pct_bp, wanted)
            try:
                info = resolve(conn, seller_role, lines, customer, discount_pct_bp, approval, today)
            except DiscountError as exc:
                err = ValidationError(str(exc))
                err.needs_approval = exc.needs_approval  # lets the POS offer the approval request
                raise err from exc
            discount_cents = info["total"]
        elif discount_cents < 0 or discount_cents > subtotal:
            raise ValidationError("Discount must be between 0 and the subtotal.")

        taxable = subtotal - discount_cents
        tax = int((Decimal(taxable) * Decimal(tax_percent) / 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        total = taxable + tax

        temp_no = "TMP-" + uuid.uuid4().hex
        cur = conn.execute(
            "INSERT INTO sales (invoice_no, user_id, customer_name, subtotal, discount, tax, total, payment_method, "
            "customer_id, discount_category, discount_pct_bp) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (temp_no, user_id, customer_name or None, subtotal, discount_cents, tax, total, payment_method,
             customer_id, info["category"] if info else ("manual" if discount_cents else "none"),
             info["applied_bp"] if info else 0),
        )
        sale_id = cur.lastrowid
        invoice_no = f"INV-{datetime.now():%Y%m%d}-{sale_id:06d}"
        conn.execute("UPDATE sales SET invoice_no=? WHERE id=?", (invoice_no, sale_id))

        for b, take, _mid in allocations:
            upd = conn.execute(
                "UPDATE batches SET quantity = quantity - ? WHERE id=? AND quantity >= ?", (take, b["id"], take))
            if upd.rowcount != 1:
                raise ValidationError("Stock changed while saving the sale. Please try again.")
            balance = conn.execute("SELECT quantity FROM batches WHERE id=?", (b["id"],)).fetchone()[0]
            conn.execute(
                "INSERT INTO sale_items (sale_id, batch_id, quantity, unit_price, unit_cost) VALUES (?,?,?,?,?)",
                (sale_id, b["id"], take, b["selling_price"], b["purchase_price"]))
            _inv_tx(conn, b["id"], "SALE", take, balance, "sale", sale_id, user_id)

        if engine:
            conn.execute(
                "INSERT INTO discount_transactions (sale_id, user_id, role, customer_id, category, requested_bp, applied_bp, "
                "max_allowed_bp, discount_amount, approval_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (sale_id, user_id, seller_role, customer_id, info["category"], info["requested_bp"], info["applied_bp"],
                 info["authority_bp"], discount_cents, approval["id"] if approval else None))
            if approval is not None:
                used = conn.execute("UPDATE discount_approvals SET status='used', used_sale_id=? WHERE id=? AND status='approved'",
                                    (sale_id, approval["id"]))
                if used.rowcount != 1:
                    raise ValidationError("This discount approval was already used.")
        pct = f" disc={info['applied_bp']}bp/{info['category']}" if info and info["applied_bp"] else ""
        log_activity(conn, user_id, "SALE_CREATED", f"{invoice_no} total={total} pay={payment_method}{pct}")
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
        before = conn.execute(
            "SELECT expiry_date, purchase_price, selling_price FROM batches WHERE id=?", (batch_id,)).fetchone()
        if before is None:
            raise ValidationError("Batch not found.")
        conn.execute(
            "UPDATE batches SET expiry_date=?, purchase_price=?, selling_price=? WHERE id=?",
            (_iso(expiry_d), pp, sp, batch_id),
        )
        changes = []
        if before["selling_price"] != sp:
            changes.append(f"sell {before['selling_price']}->{sp}")
        if before["purchase_price"] != pp:
            changes.append(f"cost {before['purchase_price']}->{pp}")
        if before["expiry_date"] != _iso(expiry_d):
            changes.append(f"expiry {before['expiry_date']}->{_iso(expiry_d)}")
        price_changed = before["selling_price"] != sp or before["purchase_price"] != pp
        action = "PRICE_CHANGED" if price_changed else "BATCH_UPDATED"
        log_activity(conn, user_id, action, f"batch={batch_id} " + ", ".join(changes or ["no change"]))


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
    total_meds = one("SELECT COUNT(*) FROM medicines WHERE is_active=1")
    meds_with_expired = one(
        "SELECT COUNT(DISTINCT b.medicine_id) FROM batches b JOIN medicines m ON m.id=b.medicine_id "
        "WHERE m.is_active=1 AND b.quantity>0 AND b.expiry_date<?", t)
    total_sales = one("SELECT COUNT(*) FROM sales")
    total_revenue = one("SELECT COALESCE(SUM(total),0) FROM sales")
    month_first = today.replace(day=1)
    months = []
    for i in range(11, -1, -1):  # last 12 calendar months, oldest first
        y, m = month_first.year, month_first.month - i
        while m <= 0:
            y, m = y - 1, m + 12
        months.append(f"{y:04d}-{m:02d}")
    by_month = {r[0]: r[1] for r in conn.execute(
        "SELECT strftime('%Y-%m', sale_date), SUM(total) FROM sales WHERE sale_date>=? GROUP BY 1", (months[0] + "-01",))}
    since = _iso(today - timedelta(days=90))
    return {
        "today_transactions": one("SELECT COUNT(*) FROM sales WHERE date(sale_date)=?", t),
        "avg_transaction": total_revenue // total_sales if total_sales else 0,
        "compliance_pct": round(100 * (1 - meds_with_expired / total_meds)) if total_meds else 100,
        "alert_count": len(low_stock_medicines(conn, today)) + len(expired) + len(near),
        "category_breakdown": [
            {"label": r[0], "value": r[1]} for r in conn.execute(
                "SELECT COALESCE(c.name,'Uncategorised'), SUM(si.quantity*si.unit_price) AS v FROM sale_items si "
                "JOIN sales s ON s.id=si.sale_id JOIN batches b ON b.id=si.batch_id JOIN medicines m ON m.id=b.medicine_id "
                "LEFT JOIN categories c ON c.id=m.category_id WHERE date(s.sale_date)>=? GROUP BY 1 ORDER BY v DESC LIMIT 8",
                (since,))],
        "top_medicines": [
            {"label": r[0], "value": r[1]} for r in conn.execute(
                "SELECT m.name || CASE WHEN m.strength<>'' THEN ' ' || m.strength ELSE '' END, SUM(si.quantity) AS q "
                "FROM sale_items si JOIN sales s ON s.id=si.sale_id JOIN batches b ON b.id=si.batch_id "
                "JOIN medicines m ON m.id=b.medicine_id WHERE date(s.sale_date)>=? GROUP BY m.id ORDER BY q DESC LIMIT 10",
                (since,))],
        "monthly_trend": [{"label": mo, "value": by_month.get(mo, 0)} for mo in months],
        "recent_purchases": conn.execute(
            "SELECT p.id, p.purchase_date, p.total_cost, s.name AS supplier FROM purchases p "
            "JOIN suppliers s ON s.id=p.supplier_id ORDER BY p.id DESC LIMIT 4").fetchall(),
        "total_medicines": total_meds,
        "total_sales": total_sales,
        "total_revenue": total_revenue,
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


# ---------------------------------------------------------------- STOCK STATUS (pills in the UI)
def stock_status(valid_stock, min_stock, expired_stock=0, next_expiry=None, today=None, near_days=30):
    """Returns a list of (label, css_class). Order matters: the most severe state comes first."""
    today = today or date.today()
    out = []
    if valid_stock == 0 or valid_stock * 2 < min_stock:
        out.append(("Critical", "bad"))
    elif valid_stock <= min_stock:
        out.append(("Low Stock", "warn"))
    else:
        out.append(("Healthy", "ok"))
    if next_expiry and next_expiry <= _iso(today + timedelta(days=near_days)):
        out.append(("Expiring Soon", "warn"))
    if expired_stock > 0:
        out.append(("Expired stock", "bad"))
    return out


# ---------------------------------------------------------------- DATA FOR EXCEL EXPORTS (all parameterised)
EXPORT_ROW_LIMIT = 50_000


def export_sales_invoices(conn, start, end):
    return conn.execute(
        "SELECT s.id, s.invoice_no, s.sale_date, u.full_name AS cashier, s.customer_name, s.payment_method, "
        "s.subtotal, s.discount, s.tax, s.total FROM sales s JOIN users u ON u.id=s.user_id "
        "WHERE date(s.sale_date) BETWEEN ? AND ? ORDER BY s.id LIMIT ?", (start, end, EXPORT_ROW_LIMIT)).fetchall()


def export_sales_lines(conn, start, end, category_id=None):
    sql = (
        "SELECT s.invoice_no, s.sale_date, u.full_name AS cashier, s.customer_name, m.name AS medicine, m.strength, "
        "COALESCE(c.name,'Uncategorised') AS category, b.batch_no, si.quantity, si.unit_price, si.unit_cost "
        "FROM sale_items si JOIN sales s ON s.id=si.sale_id JOIN users u ON u.id=s.user_id "
        "JOIN batches b ON b.id=si.batch_id JOIN medicines m ON m.id=b.medicine_id "
        "LEFT JOIN categories c ON c.id=m.category_id WHERE date(s.sale_date) BETWEEN ? AND ?"
    )
    args = [start, end]
    if category_id:
        sql += " AND m.category_id=?"
        args.append(category_id)
    return conn.execute(sql + " ORDER BY s.id, si.id LIMIT ?", (*args, EXPORT_ROW_LIMIT)).fetchall()


def export_purchases(conn, start, end, supplier_id=None):
    sql = (
        "SELECT p.id, p.purchase_date, s.name AS supplier, u.full_name AS recorded_by, p.note, p.total_cost, "
        "(SELECT COUNT(*) FROM purchase_items pi WHERE pi.purchase_id=p.id) AS lines "
        "FROM purchases p JOIN suppliers s ON s.id=p.supplier_id JOIN users u ON u.id=p.user_id "
        "WHERE date(p.purchase_date) BETWEEN ? AND ?"
    )
    args = [start, end]
    if supplier_id:
        sql += " AND p.supplier_id=?"
        args.append(supplier_id)
    return conn.execute(sql + " ORDER BY p.id LIMIT ?", (*args, EXPORT_ROW_LIMIT)).fetchall()


def export_purchase_lines(conn, start, end, supplier_id=None):
    sql = (
        "SELECT p.id AS purchase_id, p.purchase_date, s.name AS supplier, m.name AS medicine, m.strength, b.batch_no, "
        "b.expiry_date, pi.quantity, pi.unit_cost FROM purchase_items pi JOIN purchases p ON p.id=pi.purchase_id "
        "JOIN suppliers s ON s.id=p.supplier_id JOIN batches b ON b.id=pi.batch_id JOIN medicines m ON m.id=b.medicine_id "
        "WHERE date(p.purchase_date) BETWEEN ? AND ?"
    )
    args = [start, end]
    if supplier_id:
        sql += " AND p.supplier_id=?"
        args.append(supplier_id)
    return conn.execute(sql + " ORDER BY p.id, pi.id LIMIT ?", (*args, EXPORT_ROW_LIMIT)).fetchall()


def export_batches(conn, category_id=None, today=None):
    sql = (
        "SELECT m.name AS medicine, m.strength, m.brand, COALESCE(c.name,'Uncategorised') AS category, m.min_stock, "
        "b.batch_no, b.expiry_date, b.quantity, b.purchase_price, b.selling_price "
        "FROM batches b JOIN medicines m ON m.id=b.medicine_id LEFT JOIN categories c ON c.id=m.category_id "
        "WHERE m.is_active=1 AND b.quantity>0"
    )
    args = []
    if category_id:
        sql += " AND m.category_id=?"
        args.append(category_id)
    return conn.execute(sql + " ORDER BY m.name, b.expiry_date LIMIT ?", (*args, EXPORT_ROW_LIMIT)).fetchall()


def export_inventory(conn, category_id=None, today=None):
    sql = MEDICINE_STOCK_SQL
    params = {"today": _iso(today or date.today())}
    if category_id:
        sql += " AND m.category_id = :cat"
        params["cat"] = category_id
    return conn.execute(sql + " ORDER BY m.name LIMIT 5000", params).fetchall()


def profit_by_day(conn, start, end):
    return conn.execute(
        "SELECT date(s.sale_date) AS day, COUNT(*) AS invoices, SUM(s.subtotal) AS subtotal, SUM(s.discount) AS discount, "
        "COALESCE((SELECT SUM(si.quantity*si.unit_cost) FROM sale_items si JOIN sales s2 ON s2.id=si.sale_id "
        "WHERE date(s2.sale_date)=date(s.sale_date)),0) AS cogs "
        "FROM sales s WHERE date(s.sale_date) BETWEEN ? AND ? GROUP BY day ORDER BY day", (start, end)).fetchall()


def profit_by_medicine(conn, start, end):
    return conn.execute(
        "SELECT m.name AS medicine, m.strength, SUM(si.quantity) AS qty, SUM(si.quantity*si.unit_price) AS revenue, "
        "SUM(si.quantity*si.unit_cost) AS cogs FROM sale_items si JOIN sales s ON s.id=si.sale_id "
        "JOIN batches b ON b.id=si.batch_id JOIN medicines m ON m.id=b.medicine_id "
        "WHERE date(s.sale_date) BETWEEN ? AND ? GROUP BY m.id ORDER BY revenue DESC LIMIT ?",
        (start, end, EXPORT_ROW_LIMIT)).fetchall()


def purchase_spend(conn, start, end):
    return conn.execute(
        "SELECT COALESCE(SUM(total_cost),0) FROM purchases WHERE date(purchase_date) BETWEEN ? AND ?", (start, end)
    ).fetchone()[0]


def paginate(total, page, per_page=20):
    """Returns a dict the templates use for the pager (page is clamped into range)."""
    pages = max(1, -(-total // per_page))
    page = min(max(page, 1), pages)
    return {"page": page, "pages": pages, "per_page": per_page, "total": total, "offset": (page - 1) * per_page,
            "start": 0 if total == 0 else (page - 1) * per_page + 1, "end": min(total, page * per_page)}


def page_arg(value):
    return int(value) if (value or "").isdigit() and len(value) < 7 else 1
