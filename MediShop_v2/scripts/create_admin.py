"""Create the first account (asks for the password; nothing is hard-coded).
   python scripts/create_admin.py                -> admin
   python scripts/create_admin.py manager "Name" -> other roles are also possible"""
import getpass
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app, db  # noqa: E402
from app.auth import hash_password  # noqa: E402
from app.services import ValidationError, validate_password  # noqa: E402

role = sys.argv[1] if len(sys.argv) > 1 else "admin"
if role not in ("admin", "manager", "staff"):
    sys.exit("Role must be admin, manager or staff.")
username = input("Username: ").strip().lower()
full_name = input("Full name: ").strip()
password = getpass.getpass("Password (10+ chars: upper, lower, digit, symbol): ")
if password != getpass.getpass("Repeat password: "):
    sys.exit("Passwords do not match.")
try:
    validate_password(password)
except ValidationError as exc:
    sys.exit(str(exc))
app = create_app()
conn = db.connect(app.config["DATABASE"])
try:
    conn.execute("INSERT INTO users (username, full_name, password_hash, role) VALUES (?,?,?,?)",
                 (username, full_name, hash_password(password), role))
except Exception as exc:  # noqa: BLE001
    sys.exit(f"Could not create user: {exc}")
print(f"User '{username}' created with role {role}.")
