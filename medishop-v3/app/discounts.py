"""Discount policy management, approval workflow and the POS discount API. Authority is decided on the server only."""
import sqlite3
from datetime import date
from decimal import Decimal

from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for

from .auth import login_required, permission_required
from .db import get_db
from .discount_engine import (DiscountError, approver_may_approve, bp_text, cart_hash, global_max_bp, pct_to_bp,
                              seller_authority_bp)
from .notifications import notify, users_with_permission
from .rbac import rank, has_permission
from .services import ValidationError, _parse_cart, clean_text, log_activity, preview_sale

bp = Blueprint("discounts", __name__)


def _date_or_none(text, label):
    text = (text or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ValidationError(f"{label} must be a valid date.")


# ------------------------------------------------------------------------------------------- policy pages
@bp.route("/discounts")
@permission_required("view_discount_policy")
def policies():
    db = get_db()
    rows = db.execute("SELECT * FROM discount_policies ORDER BY kind, subject").fetchall()
    return render_template(
        "discount_policies.html", gmax=global_max_bp(db), bp_text=bp_text,
        role_pol=[r for r in rows if r["kind"] == "role"], cust_pol=[r for r in rows if r["kind"] == "customer"],
        promos=[r for r in rows if r["kind"] == "promo"],
        restrictions=db.execute(
            "SELECT r.*, CASE r.scope_type WHEN 'medicine' THEN (SELECT name || ' ' || strength FROM medicines WHERE id=r.scope_id) "
            "ELSE (SELECT name FROM categories WHERE id=r.scope_id) END AS target FROM discount_restrictions r ORDER BY r.id").fetchall(),
        categories=db.execute("SELECT id, name FROM categories ORDER BY name").fetchall(),
        medicines=db.execute("SELECT id, name, strength FROM medicines WHERE is_active=1 ORDER BY name LIMIT 1000").fetchall(),
        editable=has_permission(db, g.user["role"], "manage_discount_policy"))


def _audit_policy(db, what):
    log_activity(db, g.user["id"], "DISCOUNT_POLICY_CHANGED", what, request.remote_addr)
    notify(db, users_with_permission(db, "view_discount_policy", exclude_user_id=g.user["id"]), "policy",
           "Discount policy changed", what, url_for("discounts.policies"))


@bp.route("/discounts/global", methods=["POST"])
@permission_required("manage_discount_policy")
def set_global():
    db = get_db()
    try:
        bp_new = pct_to_bp(request.form.get("global_max"), "System-wide maximum")
        if bp_new is None:
            raise ValidationError("Enter a percentage.")
        old = global_max_bp(db)
        db.execute("INSERT INTO system_settings (key, value, updated_by) VALUES ('discount_global_max_bp', ?, ?) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_by=excluded.updated_by, updated_at=datetime('now','localtime')",
                   (str(bp_new), g.user["id"]))
        _audit_policy(db, f"system-wide maximum {bp_text(old)} -> {bp_text(bp_new)}")
        flash("System-wide maximum updated. Policies above it are capped automatically.", "success")
    except (DiscountError, ValidationError) as exc:
        flash(str(exc), "error")
    return redirect(url_for("discounts.policies"))


@bp.route("/discounts/policy/<int:pid>", methods=["POST"])
@permission_required("manage_discount_policy")
def update_policy(pid):
    db = get_db()
    pol = db.execute("SELECT * FROM discount_policies WHERE id=?", (pid,)).fetchone()
    if pol is None:
        abort(404)
    try:
        f = request.form
        dflt, mx = pct_to_bp(f.get("default_pct"), "Default"), pct_to_bp(f.get("max_pct"), "Maximum")
        if dflt is None or mx is None:
            raise ValidationError("Default and maximum percentages are required.")
        if dflt > mx:
            raise ValidationError("Default cannot be higher than the maximum.")
        if mx > global_max_bp(db):
            raise ValidationError(f"Maximum cannot exceed the system-wide maximum of {bp_text(global_max_bp(db))}.")
        vf, vt = _date_or_none(f.get("valid_from"), "Valid from"), _date_or_none(f.get("valid_to"), "Valid to")
        if vf and vt and vf > vt:
            raise ValidationError("'Valid from' must not be after 'Valid to'.")
        active = 1 if f.get("is_active") else 0
        db.execute("UPDATE discount_policies SET default_bp=?, max_bp=?, valid_from=?, valid_to=?, is_active=?, updated_by=?, "
                   "updated_at=datetime('now','localtime') WHERE id=?", (dflt, mx, vf, vt, active, g.user["id"], pid))
        _audit_policy(db, f"{pol['kind']}:{pol['subject']} default {bp_text(pol['default_bp'])}->{bp_text(dflt)}, "
                          f"max {bp_text(pol['max_bp'])}->{bp_text(mx)}, active {pol['is_active']}->{active}")
        flash("Policy updated.", "success")
    except (DiscountError, ValidationError) as exc:
        flash(str(exc), "error")
    return redirect(url_for("discounts.policies"))


@bp.route("/discounts/promo", methods=["POST"])
@permission_required("manage_discount_policy")
def add_promo():
    db, f = get_db(), request.form
    try:
        name = clean_text(f.get("name"), "Promotion name", 60)
        pct = pct_to_bp(f.get("pct"), "Percentage")
        if pct is None or pct <= 0 or pct > global_max_bp(db):
            raise ValidationError(f"Percentage must be above 0 and at most {bp_text(global_max_bp(db))}.")
        cat = f.get("category_id") or None
        if cat is not None and not (cat.isdigit() and db.execute("SELECT 1 FROM categories WHERE id=?", (int(cat),)).fetchone()):
            raise ValidationError("Unknown category.")
        vf, vt = _date_or_none(f.get("valid_from"), "Valid from"), _date_or_none(f.get("valid_to"), "Valid to")
        if vf and vt and vf > vt:
            raise ValidationError("'Valid from' must not be after 'Valid to'.")
        slug = "promo-" + str(db.execute("SELECT COALESCE(MAX(id),0)+1 FROM discount_policies").fetchone()[0])
        db.execute("INSERT INTO discount_policies (kind, subject, name, default_bp, max_bp, category_id, valid_from, valid_to, updated_by) "
                   "VALUES ('promo',?,?,?,?,?,?,?,?)", (slug, name, pct, pct, int(cat) if cat else None, vf, vt, g.user["id"]))
        _audit_policy(db, f"promotion '{name}' {bp_text(pct)} created")
        flash("Promotion created. It applies automatically while active and within its dates.", "success")
    except ValidationError as exc:
        flash(str(exc), "error")
    return redirect(url_for("discounts.policies"))


@bp.route("/discounts/restriction", methods=["POST"])
@permission_required("manage_discount_policy")
def add_restriction():
    db, f = get_db(), request.form
    try:
        scope = f.get("scope_type")
        sid = f.get("scope_id", "")
        table = {"medicine": "medicines", "category": "categories"}.get(scope)
        if table is None or not sid.isdigit() or not db.execute(f"SELECT 1 FROM {table} WHERE id=?", (int(sid),)).fetchone():  # table from whitelist
            raise ValidationError("Choose a valid medicine or category.")
        mx = pct_to_bp(f.get("max_pct"), "Maximum")
        if mx is None or mx > global_max_bp(db):
            raise ValidationError("Enter a maximum percentage within the system-wide limit (0 blocks all discounts).")
        db.execute("INSERT INTO discount_restrictions (scope_type, scope_id, max_bp, note) VALUES (?,?,?,?) "
                   "ON CONFLICT(scope_type, scope_id) DO UPDATE SET max_bp=excluded.max_bp, note=excluded.note, is_active=1",
                   (scope, int(sid), mx, clean_text(f.get("note"), "Note", 120, required=False) or None))
        _audit_policy(db, f"restriction {scope}#{sid} max {bp_text(mx)}")
        flash("Restriction saved.", "success")
    except ValidationError as exc:
        flash(str(exc), "error")
    return redirect(url_for("discounts.policies"))


@bp.route("/discounts/restriction/<int:rid>/toggle", methods=["POST"])
@permission_required("manage_discount_policy")
def toggle_restriction(rid):
    db = get_db()
    if not db.execute("UPDATE discount_restrictions SET is_active = 1 - is_active WHERE id=?", (rid,)).rowcount:
        abort(404)
    _audit_policy(db, f"restriction #{rid} toggled")
    return redirect(url_for("discounts.policies"))


# ------------------------------------------------------------------------------------------- approvals
def _expire_old(db):
    db.execute("UPDATE discount_approvals SET status='expired' WHERE status='pending' AND created_at < datetime('now','localtime','-1 day')")


@bp.route("/discounts/approvals")
@permission_required("approve_discount")
def approvals():
    db = get_db()
    _expire_old(db)
    rows = db.execute(
        "SELECT a.*, u.full_name AS requester, u.role AS requester_role, c.full_name AS customer, d.full_name AS decider "
        "FROM discount_approvals a JOIN users u ON u.id=a.requested_by LEFT JOIN customers c ON c.id=a.customer_id "
        "LEFT JOIN users d ON d.id=a.decided_by ORDER BY (a.status='pending') DESC, a.id DESC LIMIT 100").fetchall()
    mine = seller_authority_bp(db, g.user["role"], date.today().isoformat())
    return render_template("discount_approvals.html", rows=rows, bp_text=bp_text, my_authority=mine,
                           can_decide={r["id"]: approver_may_approve(db, g.user["role"], r["requester_role"], r["requested_bp"])
                                       for r in rows if r["status"] == "pending"})


@bp.route("/discounts/approvals/<int:aid>/decide", methods=["POST"])
@permission_required("approve_discount")
def decide(aid):
    db = get_db()
    row = db.execute("SELECT a.*, u.role AS requester_role FROM discount_approvals a JOIN users u ON u.id=a.requested_by WHERE a.id=?",
                     (aid,)).fetchone()
    if row is None:
        abort(404)
    decision = request.form.get("decision")
    note = (request.form.get("note") or "").strip()[:200]
    if row["status"] != "pending" or decision not in ("approve", "reject"):
        flash("This request can no longer be decided.", "error")
        return redirect(url_for("discounts.approvals"))
    if row["requested_by"] == g.user["id"]:
        flash("You cannot decide your own request.", "error")
        return redirect(url_for("discounts.approvals"))
    if decision == "approve":
        ok, why = approver_may_approve(db, g.user["role"], row["requester_role"], row["requested_bp"])
        if not ok:
            flash(why, "error")
            return redirect(url_for("discounts.approvals"))
    status = "approved" if decision == "approve" else "rejected"
    changed = db.execute("UPDATE discount_approvals SET status=?, decided_by=?, decided_at=datetime('now','localtime'), decision_note=? "
                         "WHERE id=? AND status='pending'", (status, g.user["id"], note or None, aid)).rowcount
    if changed:
        log_activity(db, g.user["id"], "DISCOUNT_APPROVAL_" + status.upper(),
                     f"approval#{aid} {bp_text(row['requested_bp'])} requested_by={row['requested_by']}", request.remote_addr)
        notify(db, [row["requested_by"]], "discount", f"Discount request {status}",
               f"Your {bp_text(row['requested_bp'])} discount request #{aid} was {status}." + (f" Note: {note}" if note else ""),
               url_for("sales.sale_new"))
        flash(f"Request {status}.", "success")
    return redirect(url_for("discounts.approvals"))


# ------------------------------------------------------------------------------------------- POS API
def _json_error(msg, code=400, **extra):
    return jsonify(ok=False, error=msg, **extra), code


def _customer_id(data):
    cid = data.get("customer_id")
    if cid in (None, "", 0):
        return None
    if not str(cid).isdigit():
        raise ValidationError("Invalid customer.")
    return int(cid)


def _tax():
    return Decimal(current_app.config["TAX_RATE_PERCENT"])


@bp.route("/api/discount/preview", methods=["POST"])
@permission_required("make_sales")
def api_preview():
    data = request.get_json(silent=True) or {}
    db = get_db()
    try:
        res = preview_sale(db, g.user["role"], g.user["id"], data.get("items"), _customer_id(data),
                           pct_to_bp(data.get("discount_pct"), "Discount"),
                           int(data["approval_id"]) if str(data.get("approval_id") or "").isdigit() else None, tax_percent=_tax())
    except (ValidationError, DiscountError) as exc:
        return _json_error(str(exc))
    return jsonify(ok=True, **res)


@bp.route("/api/discount/request", methods=["POST"])
@permission_required("make_sales")
def api_request():
    data = request.get_json(silent=True) or {}
    db = get_db()
    try:
        bp_req = pct_to_bp(data.get("discount_pct"), "Discount")
        cid = _customer_id(data)
        wanted = _parse_cart(data.get("items"))
        reason = clean_text(data.get("reason"), "Reason", 200, required=False) or None
        if not bp_req:
            raise ValidationError("Enter the discount percentage you need approved.")
        if bp_req > global_max_bp(db):
            raise ValidationError(f"Discount exceeds the system-wide maximum of {bp_text(global_max_bp(db))}.")
        if bp_req <= seller_authority_bp(db, g.user["role"], date.today().isoformat()):
            raise ValidationError("This discount is within your own authority; no approval is needed.")
        approvers = [u for u in users_with_permission(db, "approve_discount", min_rank_exclusive=rank(g.user["role"]))
                     if approver_may_approve(db, db.execute("SELECT role FROM users WHERE id=?", (u,)).fetchone()[0], g.user["role"], bp_req)[0]]
        if not approvers:
            raise ValidationError("No approver with enough authority is available. Ask the Super Administrator to review the policy.")
        cur = db.execute("INSERT INTO discount_approvals (requested_by, customer_id, requested_bp, cart_hash, reason) VALUES (?,?,?,?,?)",
                         (g.user["id"], cid, bp_req, cart_hash(wanted, cid, bp_req), reason))
        log_activity(db, g.user["id"], "DISCOUNT_APPROVAL_REQUESTED", f"approval#{cur.lastrowid} {bp_text(bp_req)}", request.remote_addr)
        notify(db, approvers, "discount", "Discount approval needed",
               f"{g.user['full_name']} requests {bp_text(bp_req)}." + (f" Reason: {reason}" if reason else ""), url_for("discounts.approvals"))
        return jsonify(ok=True, approval_id=cur.lastrowid, status="pending")
    except (ValidationError, DiscountError) as exc:
        return _json_error(str(exc))


@bp.route("/api/discount/approval/<int:aid>")
@permission_required("make_sales")
def api_approval_status(aid):
    row = get_db().execute("SELECT id, status, requested_bp, decision_note FROM discount_approvals WHERE id=? AND requested_by=?",
                           (aid, g.user["id"])).fetchone()  # you can only see your own requests
    if row is None:
        return _json_error("Not found.", 404)
    return jsonify(ok=True, approval_id=row["id"], status=row["status"], pct=row["requested_bp"] / 100, note=row["decision_note"])
