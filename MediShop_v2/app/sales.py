"""Sales, FEFO billing, invoices, medicine search API."""
from datetime import date
from decimal import Decimal

from flask import Blueprint, abort, current_app, g, jsonify, render_template, request, url_for

from . import rate_limited
from .auth import login_required, permission_required
from .db import get_db
from .services import ValidationError, create_sale, format_money, parse_money

bp = Blueprint("sales", __name__)


@bp.route("/sales/new")
@permission_required("make_sales")
def sale_new():
    return render_template("sale_new.html", tax_percent=current_app.config["TAX_RATE_PERCENT"])


@bp.route("/api/medicines/search")
@permission_required("make_sales")
def api_search():
    q = (request.args.get("q") or "").strip()[:60]
    if not q:
        return jsonify(ok=True, results=[])
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    today = date.today().isoformat()
    rows = get_db().execute(
        "SELECT m.id, m.name, m.strength, m.brand, "
        "COALESCE((SELECT SUM(b.quantity) FROM batches b WHERE b.medicine_id=m.id AND b.expiry_date>=:t),0) AS stock, "
        "(SELECT b.selling_price FROM batches b WHERE b.medicine_id=m.id AND b.quantity>0 AND b.expiry_date>=:t "
        " ORDER BY b.expiry_date, b.id LIMIT 1) AS price, "
        "(SELECT b.batch_no FROM batches b WHERE b.medicine_id=m.id AND b.quantity>0 AND b.expiry_date>=:t "
        " ORDER BY b.expiry_date, b.id LIMIT 1) AS batch_no, "
        "(SELECT b.expiry_date FROM batches b WHERE b.medicine_id=m.id AND b.quantity>0 AND b.expiry_date>=:t "
        " ORDER BY b.expiry_date, b.id LIMIT 1) AS expiry_date "
        "FROM medicines m WHERE m.is_active=1 AND (m.name LIKE :q ESCAPE '\\' OR m.generic_name LIKE :q ESCAPE '\\' "
        "OR m.brand LIKE :q ESCAPE '\\') ORDER BY m.name LIMIT 15", {"t": today, "q": like}).fetchall()
    return jsonify(ok=True, results=[
        {"id": r["id"], "name": r["name"], "strength": r["strength"], "brand": r["brand"], "stock": r["stock"],
         "price_cents": r["price"] or 0, "batch_no": r["batch_no"] or "", "expiry_date": r["expiry_date"] or ""}
        for r in rows])


@bp.route("/api/sales", methods=["POST"])
@permission_required("make_sales")
def api_create_sale():
    if current_app.config["RATE_LIMIT_ENABLED"] and rate_limited(f"sale:{g.user['id']}", 60, 60):
        abort(429)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(ok=False, error="Invalid request."), 400
    try:
        discount = parse_money(data.get("discount") or "0", "Discount")
        sale_id, invoice = create_sale(get_db(), g.user["id"], data.get("items"), discount, data.get("customer_name", ""),
                                       payment_method=str(data.get("payment_method") or "cash"),
                                       tax_percent=Decimal(current_app.config["TAX_RATE_PERCENT"]))
    except ValidationError as exc:
        return jsonify(ok=False, error=str(exc)), 422
    return jsonify(ok=True, invoice_no=invoice, invoice_url=url_for("sales.invoice", sale_id=sale_id)), 201


@bp.route("/sales")
@login_required
def sales_list():
    db = get_db()
    sql = "SELECT s.*, u.full_name FROM sales s JOIN users u ON u.id=s.user_id"
    args = ()
    if g.user["role"] == "staff":  # staff only see their own sales
        sql += " WHERE s.user_id=?"
        args = (g.user["id"],)
    rows = db.execute(sql + " ORDER BY s.id DESC LIMIT 300", args).fetchall()
    return render_template("sales.html", sales=rows)


@bp.route("/sales/<int:sale_id>")
@login_required
def invoice(sale_id):
    db = get_db()
    sale = db.execute("SELECT s.*, u.full_name FROM sales s JOIN users u ON u.id=s.user_id WHERE s.id=?", (sale_id,)).fetchone()
    if sale is None or (g.user["role"] == "staff" and sale["user_id"] != g.user["id"]):
        abort(404)
    items = db.execute(
        "SELECT si.*, b.batch_no, b.expiry_date, m.name, m.strength FROM sale_items si JOIN batches b ON b.id=si.batch_id "
        "JOIN medicines m ON m.id=b.medicine_id WHERE si.sale_id=? ORDER BY si.id", (sale_id,)).fetchall()
    return render_template("invoice.html", sale=sale, items=items)
