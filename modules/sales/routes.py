from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, session, url_for
from database import get_db
from modules.auth.decorators import role_required
from modules.sales.services import (
    SaleValidationError,
    complete_sale,
    get_invoice,
    list_sales,
    search_sellable_medicines,
)

sales_bp = Blueprint("sales", __name__, url_prefix="/sales")


@sales_bp.route("/", methods=["GET", "POST"])
@role_required("admin", "manager", "staff")
def sales_page():
    db = get_db()
    if request.method == "POST":
        # Support both JSON API submission and standard HTML form submission
        if request.is_json:
            payload = request.get_json(silent=True) or {}
            items = payload.get("items", [])
            discount_value = float(payload.get("discount_value", 0) or 0)
            discount_type = payload.get("discount_type", "amount")
            customer_name = payload.get("customer_name", "Walk-in Customer")
            try:
                result = complete_sale(
                    db,
                    user_id=int(session["user_id"]),
                    items=items,
                    discount_value=discount_value,
                    discount_type=discount_type,
                    customer_name=customer_name,
                )
                return jsonify(
                    {
                        "success": True,
                        "sale_id": result["sale_id"],
                        "invoice_url": url_for("sales.invoice", sale_id=result["sale_id"]),
                    }
                )
            except (SaleValidationError, ValueError, TypeError) as exc:
                return jsonify({"success": False, "error": str(exc)}), 400

        # Standard HTML form submission
        med_ids = request.form.getlist("medicine_id[]")
        quantities = request.form.getlist("quantity[]")
        items = []
        for mid, qty in zip(med_ids, quantities):
            if mid and qty:
                items.append({"medicine_id": int(mid), "quantity": int(qty)})
        try:
            result = complete_sale(
                db,
                user_id=int(session["user_id"]),
                items=items,
                discount_value=float(request.form.get("discount_value", 0) or 0),
                discount_type=request.form.get("discount_type", "amount"),
                customer_name=request.form.get("customer_name", "Walk-in Customer"),
            )
            flash(f"Sale #{result['sale_id']} completed successfully.", "success")
            return redirect(url_for("sales.invoice", sale_id=result["sale_id"]))
        except (SaleValidationError, ValueError, TypeError) as exc:
            flash(str(exc), "danger")
            return redirect(url_for("sales.sales_page"))

    medicines = search_sellable_medicines(db)
    return render_template("sales/pos.html", medicines=medicines)


@sales_bp.route("/api/search")
@role_required("admin", "manager", "staff")
def api_search_medicines():
    query = request.args.get("q", "")
    results = search_sellable_medicines(get_db(), query=query)
    return jsonify(results)


@sales_bp.route("/history")
@role_required("admin", "manager", "staff")
def sales_history():
    search = request.args.get("search", "").strip()
    start_date = request.args.get("start_date", "").strip()
    end_date = request.args.get("end_date", "").strip()

    try:
        sales = list_sales(
            get_db(),
            search=search,
            start_date=start_date or None,
            end_date=end_date or None,
        )
    except ValueError as exc:
        flash(str(exc), "danger")
        sales = []

    return render_template(
        "sales/history.html",
        sales=sales,
        search=search,
        start_date=start_date,
        end_date=end_date,
    )


@sales_bp.route("/invoice/<int:sale_id>")
@role_required("admin", "manager", "staff")
def invoice(sale_id: int):
    inv = get_invoice(get_db(), sale_id)
    if not inv:
        abort(404)
    return render_template("sales/invoice.html", invoice=inv)
