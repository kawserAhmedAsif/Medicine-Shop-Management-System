
from datetime import date
from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, session, url_for
from database import get_db
from modules.auth.decorators import role_required
from modules.purchases.services import (
    PurchaseValidationError,
    create_supplier,
    delete_supplier,
    get_purchase_detail,
    get_purchase_summary,
    get_supplier,
    list_medicines_for_purchase,
    list_purchases,
    list_suppliers,
    record_purchase,
    update_supplier,
)

purchases_bp = Blueprint("purchases", __name__, url_prefix="/purchases")


# ---- Supplier Routes ----
@purchases_bp.route("/suppliers", methods=["GET", "POST"])
@role_required("admin", "manager")
def suppliers_list():
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action", "create")
        try:
            if action == "create":
                create_supplier(
                    db,
                    request.form.get("name", ""),
                    request.form.get("phone", ""),
                    request.form.get("address", ""),
                )
                flash("Supplier added successfully.", "success")
            elif action == "delete":
                delete_supplier(db, int(request.form.get("supplier_id", 0)))
                flash("Supplier deleted.", "info")
        except (PurchaseValidationError, ValueError) as exc:
            flash(str(exc), "danger")
        return redirect(url_for("purchases.suppliers_list"))

    search = request.args.get("q", "").strip()
    suppliers = list_suppliers(db, search=search)
    return render_template("suppliers/list.html", suppliers=suppliers, search=search)


@purchases_bp.route("/suppliers/<int:supplier_id>/edit", methods=["GET", "POST"])
@role_required("admin", "manager")
def supplier_edit(supplier_id: int):
    db = get_db()
    supplier = get_supplier(db, supplier_id)
    if not supplier:
        abort(404)

    if request.method == "POST":
        try:
            update_supplier(
                db,
                supplier_id,
                request.form.get("name", ""),
                request.form.get("phone", ""),
                request.form.get("address", ""),
            )
            flash("Supplier updated successfully.", "success")
            return redirect(url_for("purchases.suppliers_list"))
        except PurchaseValidationError as exc:
            flash(str(exc), "danger")

    return render_template("suppliers/form.html", supplier=supplier)


@purchases_bp.route("/api/suppliers")
@role_required("admin", "manager")
def api_search_suppliers():
    q = request.args.get("q", "")
    return jsonify(list_suppliers(get_db(), search=q))


# ---- Purchase Routes ----
@purchases_bp.route("/new", methods=["GET", "POST"])
@role_required("admin", "manager")
def purchase_create():
    db = get_db()
    if request.method == "POST":
        med_ids = request.form.getlist("medicine_id[]")
        batch_nos = request.form.getlist("batch_no[]")
        quantities = request.form.getlist("quantity[]")
        expiry_dates = request.form.getlist("expiry_date[]")
        unit_costs = request.form.getlist("unit_cost[]")
        selling_prices = request.form.getlist("selling_price[]")

        items = []
        for mid, bno, qty, exp, ucost, sprice in zip(
            med_ids, batch_nos, quantities, expiry_dates, unit_costs, selling_prices
        ):
            if mid and bno and qty:
                items.append(
                    {
                        "medicine_id": int(mid),
                        "batch_no": bno,
                        "quantity": int(qty),
                        "expiry_date": exp,
                        "unit_cost": float(ucost),
                        "selling_price": float(sprice),
                    }
                )
        try:
            result = record_purchase(
                db,
                supplier_id=int(request.form.get("supplier_id", 0)),
                items=items,
                purchase_date=request.form.get("purchase_date") or date.today().isoformat(),
                created_by=session.get("user_id"),
            )
            flash(
                f"Purchase #{result['purchase_id']} recorded. Batch stock updated automatically.",
                "success",
            )
            return redirect(url_for("purchases.purchase_detail", purchase_id=result["purchase_id"]))
        except (PurchaseValidationError, ValueError, TypeError) as exc:
            flash(str(exc), "danger")
            return redirect(url_for("purchases.purchase_create"))

    suppliers = list_suppliers(db)
    medicines = list_medicines_for_purchase(db)
    return render_template(
        "purchases/create.html",
        suppliers=suppliers,
        medicines=medicines,
        today=date.today().isoformat(),
    )


@purchases_bp.route("/history")
@role_required("admin", "manager")
def purchase_history():
    db = get_db()
    supplier_id = request.args.get("supplier_id", type=int)
    start_date = request.args.get("start_date") or None
    end_date = request.args.get("end_date") or None

    purchases = list_purchases(
        db,
        supplier_id=supplier_id,
        start_date=start_date,
        end_date=end_date,
    )

    summary = get_purchase_summary(
        db,
        supplier_id=supplier_id,
        start_date=start_date,
        end_date=end_date,
    )

    suppliers = list_suppliers(db)

    return render_template(
        "purchases/history.html",
        purchases=purchases,
        suppliers=suppliers,
        summary=summary,
        selected_supplier=supplier_id,
        start_date=start_date or "",
        end_date=end_date or "",
    )


@purchases_bp.route("/<int:purchase_id>")
@role_required("admin", "manager")
def purchase_detail(purchase_id: int):
    detail = get_purchase_detail(get_db(), purchase_id)
    if not detail:
        abort(404)
    return render_template("purchases/detail.html", purchase=detail)
