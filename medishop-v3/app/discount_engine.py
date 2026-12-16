"""Centralised discount rules. EVERYTHING here runs on the server; the browser only ever sends a requested percentage
(and a customer id), never an amount and never an allowance.

Units: percentages are integer basis points (1% = 100 bp); money is integer paisa. Rounding is ROUND_HALF_UP per line.
"""
import hashlib
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .rbac import rank


class DiscountError(Exception):
    """Rejected discount. needs_approval=True means a higher authority could approve it."""

    def __init__(self, message, needs_approval=False, requested_bp=0):
        super().__init__(message)
        self.needs_approval = needs_approval
        self.requested_bp = requested_bp


def pct_to_bp(value, label="Discount"):
    """'7.5' -> 750. Rejects negatives, >100, more than 2 decimals and junk. None/'' -> None."""
    if value is None or str(value).strip() == "":
        return None
    try:
        d = Decimal(str(value).strip().rstrip("%"))
    except InvalidOperation:
        raise DiscountError(f"{label} must be a number.")
    if not d.is_finite() or d < 0 or d > 100:
        raise DiscountError(f"{label} must be between 0 and 100 percent.")
    bp = d * 100
    if bp != bp.to_integral_value():
        raise DiscountError(f"{label} may have at most 2 decimal places.")
    return int(bp)


def bp_text(bp):
    return f"{Decimal(bp) / 100:.2f}".rstrip("0").rstrip(".") + "%" if bp else "0%"


def _setting_int(conn, key, default):
    row = conn.execute("SELECT value FROM system_settings WHERE key=?", (key,)).fetchone()
    try:
        return int(row[0]) if row else default
    except ValueError:
        return default


def global_max_bp(conn):
    return max(0, min(10000, _setting_int(conn, "discount_global_max_bp", 2000)))


def _policy(conn, kind, subject, today):
    row = conn.execute("SELECT * FROM discount_policies WHERE kind=? AND subject=? AND is_active=1", (kind, subject)).fetchone()
    if row is None:
        return None
    if (row["valid_from"] and today < row["valid_from"]) or (row["valid_to"] and today > row["valid_to"]):
        return None
    return row


def seller_authority_bp(conn, role, today):
    """Highest manual discount this role may give on its own (never above the system-wide maximum)."""
    pol = _policy(conn, "role", role, today)
    return min(pol["max_bp"] if pol else 0, global_max_bp(conn))


def customer_entitlement(conn, customer, today):
    """Automatic discount for a registered customer. Family discount ONLY if the family record is verified."""
    if customer is None or customer["status"] != "active":
        return 0, None, "none"
    if customer["category"] == "family":
        ok = conn.execute("SELECT 1 FROM employee_family_members WHERE customer_id=? AND status='verified'", (customer["id"],)).fetchone()
        if not ok:
            return 0, None, "none"
        pol, label = _policy(conn, "customer", "family", today), "family"
    else:
        pol, label = _policy(conn, "customer", "general", today), "customer"
    if pol is None:
        return 0, None, "none"
    return min(pol["default_bp"], pol["max_bp"], global_max_bp(conn)), pol, label


def cart_hash(lines, customer_id, requested_bp):
    """Fingerprint binding an approval to one exact cart + customer + percentage."""
    parts = sorted(f"{mid}:{qty}" for mid, qty in lines.items())
    raw = "|".join(parts) + f"|c={customer_id or 0}|bp={requested_bp}"
    return hashlib.sha256(raw.encode()).hexdigest()


def resolve(conn, seller_role, lines, customer, requested_bp, approval, today=None):
    """lines: [{'medicine_id', 'category_id', 'amount'}] (amount = qty * unit price after FEFO allocation).
    approval: a discount_approvals row (status 'approved') already verified by the caller, or None.
    Returns a dict describing exactly what will be applied. Raises DiscountError when something is not allowed."""
    today = today or date.today().isoformat()
    gmax = global_max_bp(conn)
    authority = seller_authority_bp(conn, seller_role, today)
    entitled_bp, _pol, ent_label = customer_entitlement(conn, customer, today)

    promos = [p for p in conn.execute("SELECT * FROM discount_policies WHERE kind='promo' AND is_active=1").fetchall()
              if not ((p["valid_from"] and today < p["valid_from"]) or (p["valid_to"] and today > p["valid_to"]))]

    if requested_bp is not None and requested_bp > gmax:
        raise DiscountError(f"Discount exceeds the system-wide maximum of {bp_text(gmax)}.")
    needs_exception = requested_bp is not None and requested_bp > authority
    if needs_exception:
        if approval is None or approval["requested_bp"] != requested_bp:
            raise DiscountError(
                f"Your discount authority is {bp_text(authority)}. {bp_text(requested_bp)} needs approval from a higher authority.",
                needs_approval=True, requested_bp=requested_bp)

    restrictions = {(r["scope_type"], r["scope_id"]): r["max_bp"]
                    for r in conn.execute("SELECT * FROM discount_restrictions WHERE is_active=1")}
    total = 0
    subtotal = sum(l["amount"] for l in lines)
    promo_used = False
    for l in lines:
        auto = entitled_bp
        for p in promos:
            if p["category_id"] is None or p["category_id"] == l["category_id"]:
                if min(p["default_bp"], p["max_bp"], gmax) > auto:
                    auto, promo_used = min(p["default_bp"], p["max_bp"], gmax), True
        bp = max(auto, requested_bp or 0)
        caps = [restrictions[k] for k in (("medicine", l["medicine_id"]), ("category", l["category_id"])) if k in restrictions]
        if caps:
            bp = min(bp, *caps)
        l["bp"] = min(bp, gmax)
        l["discount"] = int((Decimal(l["amount"]) * l["bp"] / 10000).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        total += l["discount"]

    if needs_exception:
        category = "approved_exception"
    elif requested_bp is not None and requested_bp > max(entitled_bp, 0):
        category = "manual"
    elif entitled_bp and ent_label != "none":
        category = ent_label
    elif promo_used:
        category = "promo"
    else:
        category = "none"
    applied_bp = int((Decimal(total) * 10000 / subtotal).quantize(Decimal("1"), rounding=ROUND_HALF_UP)) if subtotal else 0
    return {"total": total, "applied_bp": applied_bp, "category": category, "requested_bp": requested_bp or 0,
            "authority_bp": authority, "remaining_bp": max(0, authority - applied_bp), "entitled_bp": entitled_bp,
            "global_max_bp": gmax, "subtotal": subtotal, "lines": lines}


def approver_may_approve(conn, approver_role, requester_role, requested_bp, today=None):
    """Approver must outrank the requester and have personal authority >= the requested percentage."""
    today = today or date.today().isoformat()
    if approver_role != "super_admin" and rank(approver_role) <= rank(requester_role):
        return False, "Only a higher-ranking user can approve this request."
    if requested_bp > global_max_bp(conn):
        return False, "The request exceeds the system-wide maximum."
    if requested_bp > seller_authority_bp(conn, approver_role, today):
        return False, "The request exceeds your own discount authority."
    return True, ""
