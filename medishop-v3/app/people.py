"""Customers (CRM), employee profiles, employee-family verification, and the customer portal."""
import re
import sqlite3
from datetime import date

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for

from .auth import hash_password, login_required, permission_required
from .db import get_db
from .discount_engine import bp_text, customer_entitlement
from .notifications import notify, users_with_permission
from .rbac import EMPLOYEE_ROLES, has_permission
from .services import ValidationError, clean_text, log_activity, page_arg, paginate, validate_password

bp = Blueprint("people", __name__)
RELATIONSHIPS = ("spouse", "child", "parent", "sibling")
MAX_FAMILY_PER_EMPLOYEE = 10


def _mobile(value, required=False):
    raw = re.sub(r"[\s-]", "", (value or "").strip())
    if not raw:
        if required:
            raise ValidationError("Mobile number is required.")
        return None
    if not re.fullmatch(r"\+?\d{7,15}", raw):
        raise ValidationError("Mobile number must be 7 to 15 digits (optional leading +).")
    return raw


def _email(value):
    value = (value or "").strip()[:120]
    if value and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
        raise ValidationError("Enter a valid email address.")
    return value or None


def _like(q):
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _customer_stats(db, cid):
    return db.execute(
        "SELECT COUNT(*) AS invoices, COALESCE(SUM(total),0) AS spent, COALESCE(SUM(discount),0) AS discounts, MAX(sale_date) AS last_purchase "
        "FROM sales WHERE customer_id=?", (cid,)).fetchone()


def _family_info(db, cust):
    if cust["category"] != "family":
        return None
    return db.execute(
        "SELECT f.membership_id, f.relationship, f.status, u.full_name AS employee_name, e.employee_code "
        "FROM employee_family_members f JOIN employee_profiles e ON e.id=f.employee_id JOIN users u ON u.id=e.user_id "
        "WHERE f.customer_id=?", (cust["id"],)).fetchone()


# =============================================================================================== customers (CRM)
@bp.route("/customers")
@permission_required("manage_customers")
def customers():
    db, q = get_db(), (request.args.get("q") or "").strip()[:60]
    where, args = "WHERE 1=1", []
    if q:
        where += " AND (c.full_name LIKE ? ESCAPE '\\' OR c.mobile LIKE ? ESCAPE '\\' OR c.customer_code LIKE ? ESCAPE '\\' OR c.email LIKE ? ESCAPE '\\')"
        args += [_like(q)] * 4
    if request.args.get("category") in ("general", "family"):
        where += " AND c.category=?"
        args.append(request.args["category"])
    total = db.execute("SELECT COUNT(*) FROM customers c " + where, args).fetchone()[0]
    pg = paginate(total, page_arg(request.args.get("page")), 20)
    rows = db.execute(
        "SELECT c.*, (SELECT COUNT(*) FROM sales s WHERE s.customer_id=c.id) AS invoices, "
        "(SELECT COALESCE(SUM(total),0) FROM sales s WHERE s.customer_id=c.id) AS spent, "
        "(SELECT MAX(sale_date) FROM sales s WHERE s.customer_id=c.id) AS last_purchase FROM customers c " + where +
        " ORDER BY c.id DESC LIMIT ? OFFSET ?", (*args, pg["per_page"], pg["offset"])).fetchall()
    return render_template("customers.html", rows=rows, q=q, pg=pg, category=request.args.get("category", ""))


def _save_customer(db, cid=None):
    f = request.form
    name = clean_text(f.get("full_name"), "Full name", 80)
    mobile, email = _mobile(f.get("mobile"), required=True), _email(f.get("email"))
    address = clean_text(f.get("address"), "Address", 200, required=False) or None
    if cid is None:
        cur = db.execute("INSERT INTO customers (full_name, mobile, email, address, created_by) VALUES (?,?,?,?,?)",
                         (name, mobile, email, address, g.user["id"]))
        cid = cur.lastrowid
        db.execute("UPDATE customers SET customer_code=? WHERE id=?", (f"CUS-{cid:06d}", cid))
        log_activity(db, g.user["id"], "CUSTOMER_CREATED", f"CUS-{cid:06d} {name}", request.remote_addr)
    else:
        db.execute("UPDATE customers SET full_name=?, mobile=?, email=?, address=? WHERE id=?", (name, mobile, email, address, cid))
        log_activity(db, g.user["id"], "CUSTOMER_UPDATED", f"customer#{cid}", request.remote_addr)
    return cid


@bp.route("/customers/new", methods=["GET", "POST"])
@permission_required("manage_customers")
def customer_new():
    if request.method == "POST":
        try:
            cid = _save_customer(get_db())
            flash("Customer registered.", "success")
            return redirect(url_for("people.customer_detail", cid=cid))
        except sqlite3.IntegrityError:
            flash("A customer with this mobile number already exists.", "error")
        except ValidationError as exc:
            flash(str(exc), "error")
        return render_template("customer_form.html", f=request.form, cust=None), 400
    return render_template("customer_form.html", f={}, cust=None)


def _customer(cid):
    row = get_db().execute("SELECT * FROM customers WHERE id=?", (cid,)).fetchone()
    if row is None:
        abort(404)
    return row


@bp.route("/customers/<int:cid>")
@permission_required("manage_customers")
def customer_detail(cid):
    db, cust = get_db(), _customer(cid)
    ent, _p, label = customer_entitlement(db, cust, date.today().isoformat())
    sales = db.execute("SELECT id, invoice_no, sale_date, subtotal, discount, total, discount_category FROM sales "
                       "WHERE customer_id=? ORDER BY id DESC LIMIT 50", (cid,)).fetchall()
    account = db.execute("SELECT username FROM users WHERE id=?", (cust["user_id"],)).fetchone() if cust["user_id"] else None
    return render_template("customer_detail.html", cust=cust, stats=_customer_stats(db, cid), sales=sales, family=_family_info(db, cust),
                           entitlement=bp_text(ent), account=account)


@bp.route("/customers/<int:cid>/edit", methods=["GET", "POST"])
@permission_required("manage_customers")
def customer_edit(cid):
    cust = _customer(cid)
    if request.method == "POST":
        try:
            _save_customer(get_db(), cid)
            flash("Customer updated.", "success")
            return redirect(url_for("people.customer_detail", cid=cid))
        except sqlite3.IntegrityError:
            flash("Another customer already uses this mobile number.", "error")
        except ValidationError as exc:
            flash(str(exc), "error")
        return render_template("customer_form.html", f=request.form, cust=cust), 400
    return render_template("customer_form.html", f=cust, cust=cust)


@bp.route("/customers/<int:cid>/toggle", methods=["POST"])
@permission_required("manage_customers")
def customer_toggle(cid):
    db, cust = get_db(), _customer(cid)
    db.execute("UPDATE customers SET status = CASE status WHEN 'active' THEN 'inactive' ELSE 'active' END WHERE id=?", (cid,))
    if cust["user_id"]:  # an inactive customer must not be able to sign in either
        db.execute("UPDATE users SET is_active = ? WHERE id=?", (1 if cust["status"] == "inactive" else 0, cust["user_id"]))
    log_activity(db, g.user["id"], "CUSTOMER_STATUS_CHANGED", f"{cust['customer_code']} -> {'active' if cust['status'] == 'inactive' else 'inactive'}", request.remote_addr)
    return redirect(url_for("people.customer_detail", cid=cid))


@bp.route("/customers/<int:cid>/account", methods=["POST"])
@permission_required("manage_users")
def customer_account(cid):
    """Creates the portal login for a customer (so they can see their own purchases)."""
    db, cust = get_db(), _customer(cid)
    try:
        if cust["user_id"]:
            raise ValidationError("This customer already has a login.")
        username = clean_text(request.form.get("username"), "Username", 30).lower()
        if not username.replace("_", "").replace(".", "").isalnum():
            raise ValidationError("Username may contain only letters, digits, dot and underscore.")
        validate_password(request.form.get("password", ""), username)
        uid = db.execute("INSERT INTO users (username, full_name, password_hash, role) VALUES (?,?,?,'customer')",
                         (username, cust["full_name"], hash_password(request.form["password"]))).lastrowid
        db.execute("UPDATE customers SET user_id=? WHERE id=?", (uid, cid))
        log_activity(db, g.user["id"], "CUSTOMER_LOGIN_CREATED", f"{cust['customer_code']} as {username}", request.remote_addr)
        flash("Customer login created.", "success")
    except sqlite3.IntegrityError:
        flash("That username is already taken.", "error")
    except ValidationError as exc:
        flash(str(exc), "error")
    return redirect(url_for("people.customer_detail", cid=cid))


@bp.route("/api/customers/search")
@login_required
def api_customer_search():
    db = get_db()
    if not (has_permission(db, g.user["role"], "make_sales") or has_permission(db, g.user["role"], "manage_customers")):
        return jsonify(ok=False, error="Not allowed."), 403
    q = (request.args.get("q") or "").strip()[:40]
    if len(q) < 2:
        return jsonify(ok=True, results=[])
    like = _like(q)
    rows = db.execute(
        "SELECT c.* FROM customers c LEFT JOIN employee_family_members f ON f.customer_id=c.id WHERE c.status='active' AND "
        "(c.full_name LIKE ? ESCAPE '\\' OR c.mobile LIKE ? ESCAPE '\\' OR c.customer_code LIKE ? ESCAPE '\\' OR f.membership_id LIKE ? ESCAPE '\\') "
        "ORDER BY c.full_name LIMIT 8", (like, like, like, like)).fetchall()
    out, today = [], date.today().isoformat()
    for c in rows:
        ent, _p, _l = customer_entitlement(db, c, today)
        fam = _family_info(db, c)
        out.append({"id": c["id"], "code": c["customer_code"], "name": c["full_name"], "mobile": c["mobile"], "category": c["category"],
                    "membership_id": fam["membership_id"] if fam else None,
                    "employee": (fam["employee_name"] + " (" + fam["employee_code"] + ")") if fam else None,
                    "relationship": fam["relationship"] if fam else None, "entitlement_pct": ent / 100,
                    "verified": bool(fam and fam["status"] == "verified") if fam else None})
    return jsonify(ok=True, results=out)


# =============================================================================================== employees
@bp.route("/employees")
@permission_required("manage_employees")
def employees():
    rows = get_db().execute(
        "SELECT u.id, u.username, u.full_name, u.role, u.is_active, e.employee_code, e.designation, e.joined_on, "
        "(SELECT COUNT(*) FROM employee_family_members f WHERE f.employee_id=e.id AND f.status='verified') AS verified_family "
        "FROM users u LEFT JOIN employee_profiles e ON e.user_id=u.id WHERE u.role IN (?,?,?,?) ORDER BY u.id", EMPLOYEE_ROLES).fetchall()
    return render_template("employees.html", rows=rows)


@bp.route("/employees/<int:uid>/profile", methods=["POST"])
@permission_required("manage_employees")
def employee_profile(uid):
    db = get_db()
    user = db.execute("SELECT id, username, role FROM users WHERE id=?", (uid,)).fetchone()
    if user is None or user["role"] not in EMPLOYEE_ROLES:
        abort(404)
    try:
        desig = clean_text(request.form.get("designation"), "Designation", 60, required=False) or None
        joined = (request.form.get("joined_on") or "").strip() or None
        if joined:
            joined = date.fromisoformat(joined).isoformat()
        existing = db.execute("SELECT id FROM employee_profiles WHERE user_id=?", (uid,)).fetchone()
        if existing:
            db.execute("UPDATE employee_profiles SET designation=?, joined_on=? WHERE id=?", (desig, joined, existing["id"]))
        else:
            eid = db.execute("INSERT INTO employee_profiles (user_id, designation, joined_on) VALUES (?,?,?)", (uid, desig, joined)).lastrowid
            db.execute("UPDATE employee_profiles SET employee_code=? WHERE id=?", (f"EMP-{eid:04d}", eid))
        log_activity(db, g.user["id"], "EMPLOYEE_PROFILE_SAVED", user["username"], request.remote_addr)
        flash("Employee profile saved.", "success")
    except (ValueError, ValidationError) as exc:
        flash(str(exc) if isinstance(exc, ValidationError) else "Joined date must be a valid date.", "error")
    return redirect(url_for("people.employees"))


# =============================================================================================== family membership
def _my_profile(db):
    return db.execute("SELECT * FROM employee_profiles WHERE user_id=?", (g.user["id"],)).fetchone()


@bp.route("/family", methods=["GET", "POST"])
@permission_required("register_family")
def family():
    db = get_db()
    profile = _my_profile(db)
    if request.method == "POST":
        try:
            if profile is None:
                raise ValidationError("You do not have an employee profile yet. Ask an administrator to create one.")
            f = request.form
            name = clean_text(f.get("full_name"), "Family member name", 80)
            rel = f.get("relationship")
            if rel not in RELATIONSHIPS:
                raise ValidationError("Choose a valid relationship.")
            if db.execute("SELECT COUNT(*) FROM employee_family_members WHERE employee_id=? AND status IN ('pending','verified')",
                          (profile["id"],)).fetchone()[0] >= MAX_FAMILY_PER_EMPLOYEE:
                raise ValidationError(f"You can register at most {MAX_FAMILY_PER_EMPLOYEE} family members.")
            mobile = _mobile(f.get("mobile"), required=True)
            if db.execute("SELECT 1 FROM customers WHERE mobile=?", (mobile,)).fetchone():
                raise ValidationError("This mobile number already belongs to a registered customer. Ask an administrator for help.")
            fid = db.execute("INSERT INTO employee_family_members (employee_id, full_name, relationship, mobile, requested_by) VALUES (?,?,?,?,?)",
                             (profile["id"], name, rel, mobile, g.user["id"])).lastrowid
            log_activity(db, g.user["id"], "FAMILY_REGISTERED", f"family#{fid} {rel}", request.remote_addr)
            notify(db, users_with_permission(db, "approve_family", exclude_user_id=g.user["id"]), "family", "Family membership approval needed",
                   f"{g.user['full_name']} registered {name} ({rel}).", url_for("people.family_manage"))
            flash("Family member registered. Administration will verify the relationship.", "success")
        except sqlite3.IntegrityError:
            flash("This family member is already registered.", "error")
        except ValidationError as exc:
            flash(str(exc), "error")
        return redirect(url_for("people.family"))
    rows = db.execute("SELECT * FROM employee_family_members WHERE employee_id=? ORDER BY id DESC", (profile["id"],)).fetchall() if profile else []
    return render_template("family.html", profile=profile, rows=rows, relationships=RELATIONSHIPS)


@bp.route("/family/manage")
@login_required
def family_manage():
    db = get_db()
    if not (has_permission(db, g.user["role"], "approve_family") or has_permission(db, g.user["role"], "request_family_verification")):
        abort(403)
    rows = db.execute(
        "SELECT f.*, u.full_name AS employee_name, e.employee_code, e.user_id AS employee_user_id, r.full_name AS verification_requester, "
        "d.full_name AS decider FROM employee_family_members f JOIN employee_profiles e ON e.id=f.employee_id JOIN users u ON u.id=e.user_id "
        "LEFT JOIN users r ON r.id=f.verification_requested_by LEFT JOIN users d ON d.id=f.decided_by "
        "ORDER BY (f.status='pending') DESC, f.id DESC LIMIT 200").fetchall()
    return render_template("family_manage.html", rows=rows, can_approve=has_permission(db, g.user["role"], "approve_family"))


def _family_row(fid):
    row = get_db().execute("SELECT f.*, e.user_id AS employee_user_id FROM employee_family_members f JOIN employee_profiles e ON e.id=f.employee_id "
                           "WHERE f.id=?", (fid,)).fetchone()
    if row is None:
        abort(404)
    return row


@bp.route("/family/<int:fid>/request", methods=["POST"])
@permission_required("request_family_verification")
def family_request(fid):
    db, row = get_db(), _family_row(fid)
    if row["status"] == "pending":
        db.execute("UPDATE employee_family_members SET verification_requested_by=? WHERE id=?", (g.user["id"], fid))
        log_activity(db, g.user["id"], "FAMILY_VERIFICATION_REQUESTED", f"family#{fid}", request.remote_addr)
        notify(db, users_with_permission(db, "approve_family", exclude_user_id=g.user["id"]), "family", "Verification requested",
               f"{g.user['full_name']} asks for a decision on {row['full_name']}.", url_for("people.family_manage"))
        flash("Verification requested from administration.", "success")
    return redirect(url_for("people.family_manage"))


@bp.route("/family/<int:fid>/decide", methods=["POST"])
@permission_required("approve_family")
def family_decide(fid):
    db, row = get_db(), _family_row(fid)
    decision, note = request.form.get("decision"), (request.form.get("note") or "").strip()[:200]
    if decision not in ("approve", "reject", "revoke"):
        abort(400)
    if row["employee_user_id"] == g.user["id"]:
        flash("You cannot decide on your own family members. Another administrator must do it.", "error")
        return redirect(url_for("people.family_manage"))
    if decision in ("approve", "reject") and row["status"] != "pending":
        flash("This request was already decided.", "error")
        return redirect(url_for("people.family_manage"))
    if decision == "revoke" and row["status"] != "verified":
        flash("Only verified memberships can be revoked.", "error")
        return redirect(url_for("people.family_manage"))
    try:
        db.execute("BEGIN IMMEDIATE")
        if decision == "approve":
            cid = db.execute("INSERT INTO customers (full_name, mobile, category, created_by) VALUES (?,?, 'family', ?)",
                             (row["full_name"], row["mobile"], g.user["id"])).lastrowid
            db.execute("UPDATE customers SET customer_code=? WHERE id=?", (f"CUS-{cid:06d}", cid))
            db.execute("UPDATE employee_family_members SET status='verified', membership_id=?, customer_id=?, decided_by=?, "
                       "decided_at=datetime('now','localtime'), decision_note=? WHERE id=?", (f"FAM-{fid:06d}", cid, g.user["id"], note or None, fid))
            action = "FAMILY_APPROVED"
        elif decision == "reject":
            db.execute("UPDATE employee_family_members SET status='rejected', decided_by=?, decided_at=datetime('now','localtime'), decision_note=? WHERE id=?",
                       (g.user["id"], note or None, fid))
            action = "FAMILY_REJECTED"
        else:
            db.execute("UPDATE employee_family_members SET status='revoked', decided_by=?, decided_at=datetime('now','localtime'), decision_note=? WHERE id=?",
                       (g.user["id"], note or None, fid))
            db.execute("UPDATE customers SET status='inactive' WHERE id=?", (row["customer_id"],))
            action = "FAMILY_REVOKED"
        log_activity(db, g.user["id"], action, f"family#{fid} {row['full_name']}", request.remote_addr)
        notify(db, [row["employee_user_id"]], "family", "Family membership " + action.split("_")[1].lower(),
               f"{row['full_name']}: {action.split('_')[1].lower()}." + (f" Note: {note}" if note else ""), url_for("people.family"))
        db.execute("COMMIT")
        flash("Done.", "success")
    except sqlite3.Error:
        db.execute("ROLLBACK")
        flash("Could not save the decision. Please try again.", "error")
    return redirect(url_for("people.family_manage"))


# =============================================================================================== customer portal
def _my_customer(db):
    row = db.execute("SELECT * FROM customers WHERE user_id=?", (g.user["id"],)).fetchone()
    if row is None:
        abort(403)
    return row


@bp.route("/me")
@login_required
def portal():
    db = get_db()
    if g.user["role"] != "customer":
        return redirect(url_for("reports.dashboard"))
    cust = _my_customer(db)
    ent, _p, _l = customer_entitlement(db, cust, date.today().isoformat())
    recent = db.execute("SELECT id, invoice_no, sale_date, total, discount FROM sales WHERE customer_id=? ORDER BY id DESC LIMIT 5", (cust["id"],)).fetchall()
    unread = db.execute("SELECT * FROM notifications WHERE user_id=? AND is_read=0 ORDER BY id DESC LIMIT 5", (g.user["id"],)).fetchall()
    return render_template("portal.html", cust=cust, stats=_customer_stats(db, cust["id"]), family=_family_info(db, cust),
                           entitlement=bp_text(ent), recent=recent, unread=unread)


@bp.route("/me/purchases")
@login_required
def portal_purchases():
    db = get_db()
    cust = _my_customer(db)
    total = db.execute("SELECT COUNT(*) FROM sales WHERE customer_id=?", (cust["id"],)).fetchone()[0]
    pg = paginate(total, page_arg(request.args.get("page")), 20)
    rows = db.execute("SELECT id, invoice_no, sale_date, subtotal, discount, discount_pct_bp, discount_category, total FROM sales "
                      "WHERE customer_id=? ORDER BY id DESC LIMIT ? OFFSET ?", (cust["id"], pg["per_page"], pg["offset"])).fetchall()
    return render_template("portal_purchases.html", rows=rows, pg=pg, bp_text=bp_text)


@bp.route("/me/profile", methods=["GET", "POST"])
@login_required
def portal_profile():
    db = get_db()
    cust = _my_customer(db)
    if request.method == "POST":
        try:
            db.execute("UPDATE customers SET mobile=?, email=?, address=? WHERE id=?",
                       (_mobile(request.form.get("mobile"), True), _email(request.form.get("email")),
                        clean_text(request.form.get("address"), "Address", 200, required=False) or None, cust["id"]))
            log_activity(db, g.user["id"], "CUSTOMER_PROFILE_UPDATED", cust["customer_code"], request.remote_addr)
            flash("Profile updated.", "success")
            return redirect(url_for("people.portal_profile"))
        except sqlite3.IntegrityError:
            flash("That mobile number is already registered to another customer.", "error")
        except ValidationError as exc:
            flash(str(exc), "error")
    return render_template("portal_profile.html", cust=db.execute("SELECT * FROM customers WHERE id=?", (cust["id"],)).fetchone())
