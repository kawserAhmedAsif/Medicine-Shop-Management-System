import sqlite3
from typing import Dict, List, Optional
from werkzeug.security import check_password_hash, generate_password_hash

VALID_ROLES = ("admin", "manager", "staff")


def authenticate_user(conn: sqlite3.Connection, username: str, password: str) -> Optional[Dict]:
    username = (username or "").strip()
    if not username or not password:
        return None
    row = conn.execute(
        "SELECT id, username, password_hash, role FROM users WHERE username = ?",
        (username,),
    ).fetchone()
    if row and check_password_hash(row["password_hash"], password):
        return {"id": row["id"], "username": row["username"], "role": row["role"]}
    return None


def list_users(conn: sqlite3.Connection) -> List[Dict]:
    rows = conn.execute(
        "SELECT id, username, role, created_at FROM users ORDER BY id ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def create_user(conn: sqlite3.Connection, username: str, password: str, role: str) -> int:
    username = (username or "").strip()
    if not username:
        raise ValueError("Username is required.")
    if not password or len(password) < 4:
        raise ValueError("Password must be at least 4 characters.")
    if role not in VALID_ROLES:
        raise ValueError(f"Invalid role '{role}'. Must be one of {VALID_ROLES}.")
    exists = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
    if exists:
        raise ValueError(f"Username '{username}' already exists.")
    cur = conn.execute(
        "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
        (username, generate_password_hash(password), role),
    )
    conn.commit()
    return cur.lastrowid


def update_user_role(conn: sqlite3.Connection, user_id: int, new_role: str) -> None:
    if new_role not in VALID_ROLES:
        raise ValueError(f"Invalid role '{new_role}'.")
    cur = conn.execute("UPDATE users SET role = ? WHERE id = ?", (new_role, user_id))
    if cur.rowcount == 0:
        raise ValueError("User not found.")
    conn.commit()


def delete_user(conn: sqlite3.Connection, user_id: int, acting_user_id: int) -> None:
    if user_id == acting_user_id:
        raise ValueError("You cannot delete your own active account.")
    try:
        cur = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        if cur.rowcount == 0:
            raise ValueError("User not found.")
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        raise ValueError("Cannot delete user because sales records reference this account.")


def has_permission(role: Optional[str], allowed_roles: tuple) -> bool:
    return bool(role and role in allowed_roles)
