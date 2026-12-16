"""Permissions are stored in the database (role_permissions) and checked on the server for every request.
The Super Administrator holds every permission implicitly; everyone else only what the matrix grants."""
from flask import g

ROLE_RANK = {"customer": 0, "staff": 1, "manager": 2, "admin": 3, "super_admin": 4}
ROLE_LABELS = {"super_admin": "Super Administrator", "admin": "Administrator", "manager": "Manager / Shop Owner",
               "staff": "Sales Staff", "customer": "Customer"}
EMPLOYEE_ROLES = ("super_admin", "admin", "manager", "staff")


def rank(role):
    return ROLE_RANK.get(role, -1)


def has_permission(conn, role, permission):
    if role == "super_admin":
        return True
    cache = g.__dict__.setdefault("_perm_cache", {})
    if role not in cache:
        cache[role] = {r[0] for r in conn.execute("SELECT permission FROM role_permissions WHERE role=?", (role,))}
    return permission in cache[role]


def can_manage_role(actor_role, target_role):
    """An actor may only create / modify users who rank strictly below them (super admin: anyone, except via the UI guard)."""
    if actor_role == "super_admin":
        return True
    return rank(target_role) < rank(actor_role) and rank(target_role) >= 0


def assignable_roles(actor_role):
    return [r for r in ROLE_RANK if can_manage_role(actor_role, r)]
