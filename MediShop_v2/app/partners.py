"""Suppliers and purchases."""
import sqlite3

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .auth import login_required, permission_required
from .db import get_db
from .services import ValidationError, clean_text, create_purchase, log_activity, page_arg, paginate

bp = Blueprint("partners", __name__)


def _supplier_fields(form):
    email = clean_text(form.get("email"), "Email", 120, required=False)
    if email and ("@" not in email or " " in email):
        raise ValidationError("Email address looks invalid.")
    return {
        "name": clean_text(form.get("name"), "Supplier name", 100),
        "phone": clean_text(form.get("phone"), "Phone", 30, required=False) or None,
        "email": email or None,
        "address": clean_text(form.get("address"), "Address", 200, required=False) or None,
    }


@bp.route("/suppliers")
@login_required
def suppliers():
    if g.user["role"] == "staff":
        abort(403)
    rows = get_db().execute(
        "SELECT s.*, (SELECT COUNT(*) FROM purchases p WHERE p.supplier_id=s.id) AS n_purchases "
        "FROM suppliers s WHERE s.is_active=1 ORDER BY s.name").fetchall()
    return render_template("suppliers.html", suppliers=rows)


@bp.route("/suppliers/new", methods=["GET", "POST"])
@permission_required("manage_partners")
def supplier_new():
    return _supplier_form(None)


@bp.route("/suppliers/<int:sid>/edit", methods=["GET", "POST"])
@permission_required("manage_partners")
def supplier_edit(sid):
    row = get_db().execute("SELECT * FROM suppliers WHERE id=? AND is_active=1", (sid,)).fetchone()
    if row is None:
        abort(404)
    return _supplier_form(row)


def _supplier_form(row):
    db = get_db()
    if request.method == "POST":
        try:
            f = _supplier_fields(request.form)
            if row is None:
                db.execute("INSERT INTO suppliers (name, phone, email, address) VALUES (:name,:phone,:email,:address)", f)
                log_activity(db, g.user["id"], "SUPPLIER_ADDED", f["name"])
            else:
                db.execute("UPDATE suppliers SET name=:name, phone=:phone, email=:email, address=:address WHERE id=:id",
                           dict(f, id=row["id"]))
                log_activity(db, g.user["id"], "SUPPLIER_UPDATED", f["name"])
            flash("Supplier saved.", "success")
            return redirect(url_for("partners.suppliers"))
        except sqlite3.IntegrityError:
            flash("A supplier with this name already exists.", "error")
        except ValidationError as exc:
            flash(str(exc), "error")
        return render_template("supplier_form.html", s=request.form, editing=row is not None), 400
    return render_template("supplier_form.html", s=row or {}, editing=row is not None)


@bp.route("/suppliers/<int:sid>")
@permission_required("manage_partners")
def supplier_detail(sid):
    db = get_db()
    s = db.execute("SELECT * FROM suppliers WHERE id=? AND is_active=1", (sid,)).fetchone()
    if s is None:
        abort(404)
    purchases = db.execute("SELECT * FROM purchases WHERE supplier_id=? ORDER BY id DESC", (sid,)).fetchall()
    return render_template("supplier_detail.html", s=s, purchases=purchases)


@bp.route("/suppliers/<int:sid>/delete", methods=["POST"])
@permission_required("manage_partners")
def supplier_delete(sid):
    db = get_db()
    row = db.execute("SELECT name FROM suppliers WHERE id=? AND is_active=1", (sid,)).fetchone()
    if row is None:
        abort(404)
    if db.execute("SELECT 1 FROM purchases WHERE supplier_id=? LIMIT 1", (sid,)).fetchone():
        db.execute("UPDATE suppliers SET is_active=0 WHERE id=?", (sid,))
        msg = "Supplier has purchase history, so it was archived instead of deleted."
    else:
        db.execute("DELETE FROM suppliers WHERE id=?", (sid,))
        msg = "Supplier deleted."
    log_activity(db, g.user["id"], "SUPPLIER_REMOVED", f"{row['name']} (#{sid})")
    flash(msg, "success")
    return redirect(url_for("partners.suppliers"))


@bp.route("/purchases")
@permission_required("manage_partners")
def purchases():
    db = get_db()
    q = (request.args.get("q") or "").strip()[:60]
    where, args = "WHERE 1=1", []
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where += " AND (s.name LIKE ? ESCAPE '\\' OR CAST(p.id AS TEXT)=? OR p.note LIKE ? ESCAPE '\\')"
        args += [like, q.lstrip("#"), like]
    base = "FROM purchases p JOIN suppliers s ON s.id=p.supplier_id " + where
    n, amount, today_n = db.execute(
        "SELECT COUNT(*), COALESCE(SUM(p.total_cost),0), COALESCE(SUM(date(p.purchase_date)=date('now','localtime')),0) " + base,
        args).fetchone()
    pg = paginate(n, page_arg(request.args.get("page")), 20)
    rows = db.execute(
        "SELECT p.*, s.name AS supplier, (SELECT COUNT(*) FROM purchase_items pi WHERE pi.purchase_id=p.id) AS lines "
        + base + " ORDER BY p.id DESC LIMIT ? OFFSET ?", (*args, pg["per_page"], pg["offset"])).fetchall()
    stats = {"count": n, "amount": amount, "today": today_n, "avg": amount // n if n else 0}
    return render_template("purchases.html", purchases=rows, q=q, pg=pg, stats=stats)


@bp.route("/purchases/new", methods=["GET", "POST"])
@permission_required("manage_partners")
def purchase_new():
    db = get_db()
    suppliers = db.execute("SELECT id, name FROM suppliers WHERE is_active=1 ORDER BY name").fetchall()
    meds = db.execute("SELECT id, name, strength, brand FROM medicines WHERE is_active=1 ORDER BY name").fetchall()
    if request.method == "POST":
        f = request.form
        keys = ("medicine_id", "batch_no", "expiry_date", "quantity", "unit_cost", "selling_price")
        cols = {k: f.getlist(k + "[]") for k in keys}
        n = len(cols["medicine_id"])
        items = [{k: (cols[k][i] if i < len(cols[k]) else "") for k in keys} for i in range(n)]
        try:
            sid = int(f.get("supplier_id", ""))
        except ValueError:
            sid = 0
        try:
            pid = create_purchase(db, g.user["id"], sid, items, f.get("note", ""))
            flash("Purchase recorded and stock updated.", "success")
            return redirect(url_for("partners.purchase_detail", pid=pid))
        except ValidationError as exc:
            flash(str(exc), "error")
        return render_template("purchase_form.html", suppliers=suppliers, meds=meds, form=f), 400
    return render_template("purchase_form.html", suppliers=suppliers, meds=meds, form={})


@bp.route("/purchases/<int:pid>")
@permission_required("manage_partners")
def purchase_detail(pid):
    db = get_db()
    p = db.execute("SELECT p.*, s.name AS supplier, u.full_name AS recorded_by FROM purchases p "
                   "JOIN suppliers s ON s.id=p.supplier_id JOIN users u ON u.id=p.user_id WHERE p.id=?", (pid,)).fetchone()
    if p is None:
        abort(404)
    items = db.execute(
        "SELECT pi.*, b.batch_no, b.expiry_date, m.name AS medicine, m.strength FROM purchase_items pi "
        "JOIN batches b ON b.id=pi.batch_id JOIN medicines m ON m.id=b.medicine_id WHERE pi.purchase_id=?", (pid,)).fetchall()
    return render_template("purchase_detail.html", p=p, items=items)
