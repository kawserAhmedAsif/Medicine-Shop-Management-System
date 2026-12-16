"""Default data (idempotent). Runs on every start but only inserts what is missing and never overwrites edits."""
import re

# permission -> roles that have it by default. super_admin is implicitly allowed everything (see rbac.py).
# These are only STARTING values: the Super Administrator can change them on the Roles & Permissions page.
DEFAULT_PERMISSIONS = {
    "manage_users": {"super_admin", "admin"},
    "manage_roles": {"super_admin"},
    "manage_settings": {"super_admin"},
    "manage_discount_policy": {"super_admin"},
    "view_discount_policy": {"super_admin", "admin", "manager"},
    "approve_discount": {"super_admin", "admin", "manager"},
    "manage_inventory": {"super_admin", "manager"},
    "manage_partners": {"super_admin", "manager"},
    "make_sales": {"super_admin", "manager", "staff"},
    "view_reports": {"super_admin", "admin", "manager"},
    "export_reports": {"super_admin", "admin", "manager"},
    "view_audit": {"super_admin", "admin"},
    "manage_customers": {"super_admin", "admin", "manager", "staff"},
    "manage_employees": {"super_admin", "admin"},
    "register_family": {"super_admin", "admin", "manager", "staff"},
    "request_family_verification": {"super_admin", "admin", "manager"},
    "approve_family": {"super_admin", "admin"},
    "view_manufacturers": {"super_admin", "admin", "manager", "staff"},
    "manage_manufacturers": {"super_admin", "admin", "manager"},
    "customer_portal": {"customer"},
}
PERMISSION_LABELS = {
    "manage_users": "Create / edit users", "manage_roles": "Edit role permissions", "manage_settings": "System settings",
    "manage_discount_policy": "Edit discount policies", "view_discount_policy": "View discount policies",
    "approve_discount": "Approve exceptional discounts", "manage_inventory": "Manage medicines & stock",
    "manage_partners": "Manage suppliers & purchases", "make_sales": "Create sales (POS)", "view_reports": "View reports",
    "export_reports": "Export reports", "view_audit": "View audit log", "manage_customers": "Manage customers",
    "manage_employees": "Manage employee profiles", "register_family": "Register family members",
    "request_family_verification": "Request family verification", "approve_family": "Approve / reject family members",
    "view_manufacturers": "View manufacturers", "manage_manufacturers": "Manage manufacturers",
    "customer_portal": "Customer portal",
}

# Starting discount configuration (basis points). Every value is editable by the Super Administrator.
DEFAULT_ROLE_POLICIES = [  # subject, name, default_bp, max_bp
    ("super_admin", "Super Administrator limit", 0, 2000),
    ("admin", "Administrator limit", 0, 1500),
    ("manager", "Manager limit", 0, 1200),
    ("staff", "Sales staff limit", 0, 800),
]
DEFAULT_CUSTOMER_POLICIES = [
    ("general", "General customer discount", 300, 300),
    ("family", "Employee family discount", 1000, 1000),
]
DEFAULT_GLOBAL_MAX_BP = 2000

MANUFACTURERS = [
    "Square Pharmaceuticals PLC", "Incepta Pharmaceuticals Ltd.", "Beximco Pharmaceuticals Ltd.",
    "Healthcare Pharmaceuticals Ltd.", "Renata PLC", "Eskayef Pharmaceuticals Ltd. (SK+F)", "Aristopharma Ltd.",
    "Opsonin Pharma Ltd.", "Popular Pharmaceuticals Ltd.", "The ACME Laboratories Ltd.",
    "Advanced Chemical Industries PLC (ACI)", "Radiant Pharmaceuticals Ltd.", "Drug International Ltd.",
    "Beacon Pharmaceuticals PLC", "Unimed Unihealth Pharmaceuticals Ltd.", "Ibn Sina Pharmaceutical Industry PLC",
    "Orion Pharma Ltd.", "Ziska Pharmaceuticals Ltd.", "Navana Pharmaceuticals Ltd.", "General Pharmaceuticals Ltd.",
]


def _norm(text):
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def seed_defaults(conn):
    for perm, roles in DEFAULT_PERMISSIONS.items():
        # Seed a permission only the first time we see it, so later edits by the Super Administrator are never undone.
        known = conn.execute("SELECT 1 FROM system_settings WHERE key=?", ("perm_seeded:" + perm,)).fetchone()
        if known:
            continue
        for role in roles:
            conn.execute("INSERT OR IGNORE INTO role_permissions (role, permission) VALUES (?,?)", (role, perm))
        conn.execute("INSERT INTO system_settings (key, value) VALUES (?, '1')", ("perm_seeded:" + perm,))

    conn.execute("INSERT OR IGNORE INTO system_settings (key, value) VALUES ('discount_global_max_bp', ?)",
                 (str(DEFAULT_GLOBAL_MAX_BP),))
    for subject, name, dflt, mx in DEFAULT_ROLE_POLICIES:
        conn.execute("INSERT OR IGNORE INTO discount_policies (kind, subject, name, default_bp, max_bp) VALUES ('role',?,?,?,?)",
                     (subject, name, dflt, mx))
    for subject, name, dflt, mx in DEFAULT_CUSTOMER_POLICIES:
        conn.execute("INSERT OR IGNORE INTO discount_policies (kind, subject, name, default_bp, max_bp) VALUES ('customer',?,?,?,?)",
                     (subject, name, dflt, mx))

    if not conn.execute("SELECT 1 FROM system_settings WHERE key='manufacturers_seeded'").fetchone():
        for name in MANUFACTURERS:
            conn.execute("INSERT OR IGNORE INTO pharmaceutical_manufacturers (name) VALUES (?)", (name,))
        # Link existing medicines whose free-text manufacturer clearly names a seeded company (never guesses).
        by_norm = {_norm(r["name"]): r["id"] for r in conn.execute("SELECT id, name FROM pharmaceutical_manufacturers")}
        for med in conn.execute("SELECT id, manufacturer FROM medicines WHERE manufacturer_id IS NULL AND manufacturer IS NOT NULL").fetchall():
            n = _norm(med["manufacturer"])
            hit = by_norm.get(n) or next((mid for key, mid in by_norm.items() if n and (key.startswith(n) or n == key.split(" ")[0] and len(n) > 3)), None)
            if hit:
                conn.execute("UPDATE medicines SET manufacturer_id=? WHERE id=?", (hit, med["id"]))
        conn.execute("INSERT INTO system_settings (key, value) VALUES ('manufacturers_seeded','1')")
