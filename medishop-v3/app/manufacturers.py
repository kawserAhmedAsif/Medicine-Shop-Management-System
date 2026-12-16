"""Pharmaceutical manufacturer master data. Deliberately separate from suppliers/distributors (a manufacturer makes the
product; a supplier sells it to the shop)."""
import os
import re
import sqlite3
import uuid

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, send_file, url_for

from .auth import login_required, permission_required
from .db import get_db
from .services import ValidationError, clean_text, log_activity, page_arg, paginate

bp = Blueprint("manufacturers", __name__)
MAX_LOGO_BYTES = 512 * 1024
# Only raster formats with a verified signature. SVG is refused on purpose (it can carry scripts).
_SIGNATURES = (("png", b"\x89PNG\r\n\x1a\n", "image/png"), ("jpg", b"\xff\xd8\xff", "image/jpeg"))


def _logo_dir():
    path = os.path.join(current_app.instance_path, "uploads", "logos")
    os.makedirs(path, exist_ok=True)
    return path


def _like(q):
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _sniff(data):
    for ext, magic, mime in _SIGNATURES:
        if data.startswith(magic):
            return ext, mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return None, None


def _save_logo(file_storage):
    """Validates by CONTENT (not the file name), re-names to a random id, returns the stored file name or None."""
    if file_storage is None or not file_storage.filename:
        return None
    data = file_storage.read(MAX_LOGO_BYTES + 1)
    if len(data) > MAX_LOGO_BYTES:
        raise ValidationError("Logo must be 512 KB or smaller.")
    ext, _mime = _sniff(data)
    if ext is None:
        raise ValidationError("Logo must be a PNG, JPEG or WebP image.")
    name = uuid.uuid4().hex + "." + ext
    with open(os.path.join(_logo_dir(), name), "wb") as fh:
        fh.write(data)
    return name


def _fields():
    f = request.form
    website = (f.get("website") or "").strip()[:200]
    if website and not re.fullmatch(r"https?://[^\s<>\"']+", website):
        raise ValidationError("Website must start with http:// or https://")
    email = (f.get("email") or "").strip()[:120]
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise ValidationError("Enter a valid email address.")
    phone = (f.get("phone") or "").strip()[:30]
    if phone and not re.fullmatch(r"[0-9+()\-\s]{5,30}", phone):
        raise ValidationError("Phone may contain digits, spaces, + - ( ) only.")
    return {"name": clean_text(f.get("name"), "Manufacturer name", 120), "phone": phone or None, "email": email or None,
            "address": clean_text(f.get("address"), "Address", 200, required=False) or None, "website": website or None}


@bp.route("/manufacturers")
@permission_required("view_manufacturers")
def manufacturers():
    db, q, status = get_db(), (request.args.get("q") or "").strip()[:60], request.args.get("status", "")
    where, args = "WHERE 1=1", []
    if q:
        where += " AND (p.name LIKE ? ESCAPE '\\' OR p.website LIKE ? ESCAPE '\\')"
        args += [_like(q)] * 2
    if status in ("active", "inactive"):
        where += " AND p.is_active=?"
        args.append(1 if status == "active" else 0)
    total = db.execute("SELECT COUNT(*) FROM pharmaceutical_manufacturers p " + where, args).fetchone()[0]
    pg = paginate(total, page_arg(request.args.get("page")), 20)
    rows = db.execute(
        "SELECT p.*, (SELECT COUNT(*) FROM medicines m WHERE m.manufacturer_id=p.id AND m.is_active=1) AS medicines, "
        "(SELECT COALESCE(SUM(b.quantity),0) FROM batches b JOIN medicines m ON m.id=b.medicine_id WHERE m.manufacturer_id=p.id) AS stock_units, "
        "(SELECT COALESCE(SUM(b.quantity*b.purchase_price),0) FROM batches b JOIN medicines m ON m.id=b.medicine_id WHERE m.manufacturer_id=p.id) AS stock_value, "
        "(SELECT COALESCE(SUM(pi.quantity*pi.unit_cost),0) FROM purchase_items pi JOIN batches b ON b.id=pi.batch_id JOIN medicines m ON m.id=b.medicine_id "
        "WHERE m.manufacturer_id=p.id) AS purchased FROM pharmaceutical_manufacturers p " + where + " ORDER BY p.name LIMIT ? OFFSET ?",
        (*args, pg["per_page"], pg["offset"])).fetchall()
    return render_template("manufacturers.html", rows=rows, q=q, status=status, pg=pg)


@bp.route("/manufacturers/new", methods=["GET", "POST"])
@permission_required("manage_manufacturers")
def manufacturer_new():
    return _form(None)


@bp.route("/manufacturers/<int:mid>/edit", methods=["GET", "POST"])
@permission_required("manage_manufacturers")
def manufacturer_edit(mid):
    return _form(_one(mid))


def _one(mid):
    row = get_db().execute("SELECT * FROM pharmaceutical_manufacturers WHERE id=?", (mid,)).fetchone()
    if row is None:
        abort(404)
    return row


def _form(row):
    db = get_db()
    if request.method == "POST":
        new_logo = None
        try:
            f = _fields()
            new_logo = _save_logo(request.files.get("logo"))
            if row is None:
                mid = db.execute("INSERT INTO pharmaceutical_manufacturers (name, phone, email, address, website, logo_file) VALUES (?,?,?,?,?,?)",
                                 (f["name"], f["phone"], f["email"], f["address"], f["website"], new_logo)).lastrowid
                log_activity(db, g.user["id"], "MANUFACTURER_ADDED", f"{f['name']} (#{mid})", request.remote_addr)
            else:
                mid = row["id"]
                db.execute("UPDATE pharmaceutical_manufacturers SET name=?, phone=?, email=?, address=?, website=?, logo_file=COALESCE(?, logo_file) WHERE id=?",
                           (f["name"], f["phone"], f["email"], f["address"], f["website"], new_logo, mid))
                if new_logo and row["logo_file"]:
                    try:
                        os.remove(os.path.join(_logo_dir(), os.path.basename(row["logo_file"])))
                    except OSError:
                        pass
                log_activity(db, g.user["id"], "MANUFACTURER_UPDATED", f"{f['name']} (#{mid})", request.remote_addr)
            flash("Manufacturer saved.", "success")
            return redirect(url_for("manufacturers.manufacturer_detail", mid=mid))
        except sqlite3.IntegrityError:
            flash("A manufacturer with this name already exists.", "error")
        except ValidationError as exc:
            flash(str(exc), "error")
        if new_logo:  # form failed after the file was written: do not leave orphan files behind
            try:
                os.remove(os.path.join(_logo_dir(), new_logo))
            except OSError:
                pass
        return render_template("manufacturer_form.html", f=request.form, row=row), 400
    return render_template("manufacturer_form.html", f=row or {}, row=row)


@bp.route("/manufacturers/<int:mid>")
@permission_required("view_manufacturers")
def manufacturer_detail(mid):
    db, row = get_db(), _one(mid)
    meds = db.execute(
        "SELECT m.id, m.name, m.strength, m.dosage_form, COALESCE(SUM(b.quantity),0) AS stock, COALESCE(SUM(b.quantity*b.purchase_price),0) AS value "
        "FROM medicines m LEFT JOIN batches b ON b.medicine_id=m.id WHERE m.manufacturer_id=? AND m.is_active=1 GROUP BY m.id ORDER BY m.name",
        (mid,)).fetchall()
    purchases = db.execute(
        "SELECT COALESCE(SUM(pi.quantity),0) AS units, COALESCE(SUM(pi.quantity*pi.unit_cost),0) AS cost FROM purchase_items pi "
        "JOIN batches b ON b.id=pi.batch_id JOIN medicines m ON m.id=b.medicine_id WHERE m.manufacturer_id=?", (mid,)).fetchone()
    return render_template("manufacturer_detail.html", m=row, meds=meds, purchases=purchases)


@bp.route("/manufacturers/<int:mid>/toggle", methods=["POST"])
@permission_required("manage_manufacturers")
def manufacturer_toggle(mid):
    db, row = get_db(), _one(mid)
    db.execute("UPDATE pharmaceutical_manufacturers SET is_active = 1 - is_active WHERE id=?", (mid,))
    log_activity(db, g.user["id"], "MANUFACTURER_STATUS_CHANGED", f"{row['name']} -> {'inactive' if row['is_active'] else 'active'}", request.remote_addr)
    return redirect(url_for("manufacturers.manufacturer_detail", mid=mid))


@bp.route("/manufacturers/<int:mid>/logo")
@login_required
def manufacturer_logo(mid):
    row = _one(mid)
    if not row["logo_file"]:
        abort(404)
    path = os.path.join(_logo_dir(), os.path.basename(row["logo_file"]))
    if not os.path.isfile(path):
        abort(404)
    with open(path, "rb") as fh:
        _ext, mime = _sniff(fh.read(16))
    return send_file(path, mimetype=mime or "application/octet-stream", max_age=0)
