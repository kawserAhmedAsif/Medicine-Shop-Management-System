"""Medicines, categories, batches, manual stock operations."""
import re
import sqlite3
from datetime import date

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from .auth import login_required, permission_required
from .db import get_db
from .services import (
    page_arg, paginate, stock_status,
    MEDICINE_STOCK_SQL, ValidationError, adjust_stock, add_batch, clean_text, log_activity, parse_int,
    transaction, update_batch,
)

bp = Blueprint("inventory", __name__)


def _manufacturer_id(raw):
    raw = (raw or "").strip()
    if not raw:
        return None
    row = get_db().execute("SELECT id FROM pharmaceutical_manufacturers WHERE id=? AND is_active=1", (int(raw) if raw.isdigit() else -1,)).fetchone()
    if row is None:
        raise ValidationError("Choose a manufacturer from the list.")
    return row["id"]


def _code(raw, label):
    raw = (raw or "").strip()
    if raw and not re.fullmatch(r"[A-Za-z0-9._\-]{1,64}", raw):
        raise ValidationError(f"{label} may contain only letters, digits, dot, dash and underscore (max 64).")
    return raw or None


def _medicine_fields(form):
    cat = form.get("category_id") or ""
    return {
        "name": clean_text(form.get("name"), "Medicine name", 100),
        "generic_name": clean_text(form.get("generic_name"), "Generic name", 100, required=False) or None,
        "brand": clean_text(form.get("brand"), "Brand", 80, required=False),
        "strength": clean_text(form.get("strength"), "Strength", 40, required=False),
        "manufacturer_id": _manufacturer_id(form.get("manufacturer_id")),
        "dosage_form": clean_text(form.get("dosage_form"), "Dosage form", 40, required=False) or None,
        "barcode": _code(form.get("barcode"), "Barcode"),
        "sku": _code(form.get("sku"), "SKU"),
        "description": clean_text(form.get("description"), "Description", 500, required=False) or None,
        "storage_instructions": clean_text(form.get("storage_instructions"), "Storage instructions", 200, required=False) or None,
        "rx_required": 1 if form.get("rx_required") else 0,
        "category_id": parse_int(cat, "Category", 1, 10**9) if cat else None,
        "min_stock": parse_int(form.get("min_stock", "10"), "Minimum stock", 0, 1_000_000),
    }


def _manufacturers():
    return get_db().execute("SELECT id, name FROM pharmaceutical_manufacturers WHERE is_active=1 ORDER BY name").fetchall()


def _categories():
    return get_db().execute("SELECT id, name FROM categories ORDER BY name").fetchall()


@bp.route("/medicines")
@login_required
def medicines():
    q = (request.args.get("q") or "").strip()[:60]
    cat = request.args.get("category", "")
    status = request.args.get("status", "")
    sql = MEDICINE_STOCK_SQL
    params = {"today": date.today().isoformat()}
    if q:
        sql += " AND (m.name LIKE :q ESCAPE '\\' OR m.generic_name LIKE :q ESCAPE '\\' OR m.brand LIKE :q ESCAPE '\\')"
        params["q"] = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    if cat.isdigit():
        sql += " AND m.category_id = :cat"
        params["cat"] = int(cat)
    rows = get_db().execute(sql + " ORDER BY m.name LIMIT 500", params).fetchall()
    if status == "low":
        rows = [r for r in rows if r["valid_stock"] <= r["min_stock"]]
    elif status == "expired":
        rows = [r for r in rows if r["expired_stock"] > 0]
    near = current_app.config["NEAR_EXPIRY_DAYS"]
    pg = paginate(len(rows), page_arg(request.args.get("page")), 20)
    rows = rows[pg["offset"]: pg["offset"] + pg["per_page"]]
    today = date.today()
    statuses = {r["id"]: stock_status(r["valid_stock"], r["min_stock"], r["expired_stock"], r["next_expiry"], today, near)
                for r in rows}
    return render_template("medicines.html", medicines=rows, categories=_categories(), q=q, cat=cat, status=status,
                           statuses=statuses, pg=pg)


@bp.route("/medicines/new", methods=["GET", "POST"])
@permission_required("manage_inventory")
def medicine_new():
    return _medicine_form(None)


@bp.route("/medicines/<int:mid>/edit", methods=["GET", "POST"])
@permission_required("manage_inventory")
def medicine_edit(mid):
    row = get_db().execute("SELECT * FROM medicines WHERE id=? AND is_active=1", (mid,)).fetchone()
    if row is None:
        abort(404)
    return _medicine_form(row)


def _medicine_form(row):
    db = get_db()
    if request.method == "POST":
        try:
            f = _medicine_fields(request.form)
            f["manufacturer"] = (db.execute("SELECT name FROM pharmaceutical_manufacturers WHERE id=?", (f["manufacturer_id"],)).fetchone()[0]
                                 if f["manufacturer_id"] else None)  # legacy text column stays in sync for old reports
            with transaction(db):
                if row is None:
                    cur = db.execute(
                        "INSERT INTO medicines (name, generic_name, brand, strength, manufacturer, manufacturer_id, category_id, min_stock, "
                        "dosage_form, barcode, sku, description, storage_instructions, rx_required) VALUES (:name,:generic_name,:brand,"
                        ":strength,:manufacturer,:manufacturer_id,:category_id,:min_stock,:dosage_form,:barcode,:sku,:description,"
                        ":storage_instructions,:rx_required)", f)
                    mid = cur.lastrowid
                    log_activity(db, g.user["id"], "MEDICINE_ADDED", f"{f['name']} (#{mid})")
                else:
                    mid = row["id"]
                    db.execute(
                        "UPDATE medicines SET name=:name, generic_name=:generic_name, brand=:brand, strength=:strength, "
                        "manufacturer=:manufacturer, manufacturer_id=:manufacturer_id, category_id=:category_id, min_stock=:min_stock, "
                        "dosage_form=:dosage_form, barcode=:barcode, sku=:sku, description=:description, "
                        "storage_instructions=:storage_instructions, rx_required=:rx_required WHERE id=:id",
                        dict(f, id=mid))
                    log_activity(db, g.user["id"], "MEDICINE_UPDATED", f"{f['name']} (#{mid})")
            flash("Medicine saved.", "success")
            return redirect(url_for("inventory.medicine_detail", mid=mid))
        except sqlite3.IntegrityError as exc:
            text = str(exc).lower()
            flash("This barcode is already used by another medicine." if "barcode" in text else
                  "This SKU is already used by another medicine." if "sku" in text else
                  "A medicine with the same name, brand and strength already exists, or the category is invalid.", "error")
        except ValidationError as exc:
            flash(str(exc), "error")
        return render_template("medicine_form.html", m=request.form, editing=row is not None, categories=_categories(),
                               manufacturers=_manufacturers()), 400
    return render_template("medicine_form.html", m=row or {"min_stock": 10}, editing=row is not None, categories=_categories(),
                           manufacturers=_manufacturers())


@bp.route("/medicines/<int:mid>")
@login_required
def medicine_detail(mid):
    db = get_db()
    row = db.execute(MEDICINE_STOCK_SQL + " AND m.id=:id", {"today": date.today().isoformat(), "id": mid}).fetchone()
    if row is None:
        abort(404)
    batches = db.execute("SELECT * FROM batches WHERE medicine_id=? ORDER BY expiry_date, id", (mid,)).fetchall()
    return render_template("medicine_detail.html", m=row, batches=batches, today=date.today().isoformat())


@bp.route("/medicines/<int:mid>/delete", methods=["POST"])
@permission_required("manage_inventory")
def medicine_delete(mid):
    db = get_db()
    with transaction(db):
        row = db.execute("SELECT id, name FROM medicines WHERE id=? AND is_active=1", (mid,)).fetchone()
        if row is None:
            abort(404)
        used = db.execute("SELECT 1 FROM batches WHERE medicine_id=? LIMIT 1", (mid,)).fetchone()
        if used:
            # history must be preserved -> hide instead of delete
            db.execute("UPDATE medicines SET is_active=0 WHERE id=?", (mid,))
            msg = "Medicine has batch history, so it was archived (hidden) instead of deleted."
        else:
            db.execute("DELETE FROM medicines WHERE id=?", (mid,))
            msg = "Medicine deleted."
        log_activity(db, g.user["id"], "MEDICINE_REMOVED", f"{row['name']} (#{mid})")
    flash(msg, "success")
    return redirect(url_for("inventory.medicines"))


@bp.route("/medicines/<int:mid>/batches", methods=["POST"])
@permission_required("manage_inventory")
def batch_add(mid):
    f = request.form
    try:
        add_batch(get_db(), g.user["id"], mid, f.get("batch_no"), f.get("expiry_date"), f.get("quantity", "0"),
                  f.get("purchase_price"), f.get("selling_price"))
        flash("Batch added.", "success")
    except ValidationError as exc:
        flash(str(exc), "error")
    return redirect(url_for("inventory.medicine_detail", mid=mid))


def _batch_or_404(bid):
    row = get_db().execute("SELECT * FROM batches WHERE id=?", (bid,)).fetchone()
    if row is None:
        abort(404)
    return row


@bp.route("/batches/<int:bid>/edit", methods=["POST"])
@permission_required("manage_inventory")
def batch_edit(bid):
    batch = _batch_or_404(bid)
    f = request.form
    try:
        update_batch(get_db(), g.user["id"], bid, f.get("expiry_date"), f.get("purchase_price"), f.get("selling_price"))
        flash("Batch updated.", "success")
    except ValidationError as exc:
        flash(str(exc), "error")
    return redirect(url_for("inventory.medicine_detail", mid=batch["medicine_id"]))


@bp.route("/batches/<int:bid>/adjust", methods=["POST"])
@permission_required("manage_inventory")
def batch_adjust(bid):
    batch = _batch_or_404(bid)
    f = request.form
    try:
        adjust_stock(get_db(), g.user["id"], bid, f.get("direction"), f.get("quantity"), f.get("reason"))
        flash("Stock updated.", "success")
    except ValidationError as exc:
        flash(str(exc), "error")
    return redirect(url_for("inventory.medicine_detail", mid=batch["medicine_id"]))


@bp.route("/categories", methods=["GET", "POST"])
@login_required
def categories():
    db = get_db()
    if request.method == "POST":
        if g.user["role"] != "manager":
            abort(403)
        try:
            name = clean_text(request.form.get("name"), "Category name", 60)
            db.execute("INSERT INTO categories (name) VALUES (?)", (name,))
            log_activity(db, g.user["id"], "CATEGORY_ADDED", name)
            flash("Category added.", "success")
        except sqlite3.IntegrityError:
            flash("That category already exists.", "error")
        except ValidationError as exc:
            flash(str(exc), "error")
        return redirect(url_for("inventory.categories"))
    rows = db.execute(
        "SELECT c.id, c.name, (SELECT COUNT(*) FROM medicines m WHERE m.category_id=c.id AND m.is_active=1) AS n "
        "FROM categories c ORDER BY c.name").fetchall()
    return render_template("categories.html", categories=rows)


@bp.route("/categories/<int:cid>/delete", methods=["POST"])
@permission_required("manage_inventory")
def category_delete(cid):
    db = get_db()
    if db.execute("SELECT 1 FROM medicines WHERE category_id=? LIMIT 1", (cid,)).fetchone():
        flash("This category is used by medicines and cannot be deleted.", "error")
    else:
        db.execute("DELETE FROM categories WHERE id=?", (cid,))
        log_activity(db, g.user["id"], "CATEGORY_DELETED", f"#{cid}")
        flash("Category deleted.", "success")
    return redirect(url_for("inventory.categories"))
