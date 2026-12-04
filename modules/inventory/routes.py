from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from database import get_db
from modules.auth.decorators import role_required
from modules.inventory.services import (
    create_batch,
    create_category,
    create_medicine,
    delete_category,
    delete_medicine,
    list_batches,
    list_categories,
    list_medicines,
    update_batch,
    update_category,
    update_medicine,
    update_min_stock,
)

inventory_bp = Blueprint("inventory", __name__, url_prefix="/inventory")


@inventory_bp.route("/categories", methods=["GET", "POST"])
@role_required("admin", "manager")
def categories():
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action", "create")
        try:
            if action == "create":
                create_category(db, request.form.get("name", ""))
                flash("Category added.", "success")
            elif action == "update":
                update_category(db, int(request.form.get("category_id", 0)), request.form.get("name", ""))
                flash("Category updated.", "success")
            elif action == "delete":
                delete_category(db, int(request.form.get("category_id", 0)))
                flash("Category deleted.", "info")
        except ValueError as exc:
            flash(str(exc), "danger")
        return redirect(url_for("inventory.categories"))

    items = list_categories(db)
    return render_template("inventory/categories.html", categories=items)


@inventory_bp.route("/medicines", methods=["GET", "POST"])
@role_required("admin", "manager")
def medicines():
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action", "create")
        try:
            if action == "create":
                create_medicine(
                    db,
                    request.form.get("name", ""),
                    request.form.get("brand", ""),
                    request.form.get("strength", ""),
                    int(request.form.get("category_id", 0)),
                    int(request.form.get("min_stock", 10)),
                )
                flash("Medicine added to inventory.", "success")
            elif action == "update":
                update_medicine(
                    db,
                    int(request.form.get("medicine_id", 0)),
                    request.form.get("name", ""),
                    request.form.get("brand", ""),
                    request.form.get("strength", ""),
                    int(request.form.get("category_id", 0)),
                    int(request.form.get("min_stock", 10)),
                )
                flash("Medicine updated.", "success")
            elif action == "update_min_stock":
                update_min_stock(
                    db,
                    int(request.form.get("medicine_id", 0)),
                    int(request.form.get("min_stock", 10)),
                )
                flash("Minimum stock level updated.", "success")
            elif action == "delete":
                delete_medicine(db, int(request.form.get("medicine_id", 0)))
                flash("Medicine deleted.", "info")
        except (ValueError, TypeError) as exc:
            flash(str(exc), "danger")
        return redirect(url_for("inventory.medicines"))

    search = request.args.get("q", "").strip()
    cat_filter = request.args.get("category_id", type=int)
    meds = list_medicines(db, search=search, category_id=cat_filter)
    cats = list_categories(db)
    return render_template(
        "inventory/medicines.html",
        medicines=meds,
        categories=cats,
        search=search,
        selected_category=cat_filter,
    )


@inventory_bp.route("/batches", methods=["GET", "POST"])
@role_required("admin", "manager")
def batches():
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action", "create")
        try:
            if action == "create":
                create_batch(
                    db,
                    int(request.form.get("medicine_id", 0)),
                    request.form.get("batch_no", ""),
                    int(request.form.get("quantity", 0)),
                    request.form.get("expiry_date", ""),
                    float(request.form.get("purchase_price", 0)),
                    float(request.form.get("selling_price", 0)),
                )
                flash("Batch added successfully.", "success")
            elif action == "update":
                update_batch(
                    db,
                    int(request.form.get("batch_id", 0)),
                    request.form.get("batch_no", ""),
                    int(request.form.get("quantity", 0)),
                    request.form.get("expiry_date", ""),
                    float(request.form.get("purchase_price", 0)),
                    float(request.form.get("selling_price", 0)),
                )
                flash("Batch updated.", "success")
        except (ValueError, TypeError) as exc:
            flash(str(exc), "danger")
        return redirect(url_for("inventory.batches"))

    med_filter = request.args.get("medicine_id", type=int)
    near_days = current_app.config.get("NEAR_EXPIRY_DAYS", 30)
    batch_list = list_batches(db, medicine_id=med_filter, near_expiry_days=near_days)
    meds = list_medicines(db)
    return render_template(
        "inventory/batches.html",
        batches=batch_list,
        medicines=meds,
        selected_medicine=med_filter,
        near_expiry_days=near_days,
    )
