"""One-time migration: encrypt an existing PLAINTEXT database with SQLCipher.
Needs:  pip install sqlcipher3-binary   and   DB_ENCRYPTION_KEY in .env.   Stop the app first.
    python scripts/encrypt_db.py
The plaintext file is kept as <db>.plain.bak - take a backup, verify the app works, then delete it securely."""
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import _load_dotenv, db  # noqa: E402

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_load_dotenv(os.path.join(root, ".env"))  # create_app() is NOT used: it would try to open the plaintext file with the key
path = os.environ.get("DATABASE_PATH") or os.path.join(root, "instance", "medishop.db")
if not os.path.isabs(path):
    path = os.path.join(root, path)
key = db.encryption_key()
if not key or not db.sqlcipher_available():
    sys.exit("Set DB_ENCRYPTION_KEY and install sqlcipher3-binary first.")
tmp = path + ".enc.tmp"
if os.path.exists(tmp):
    os.remove(tmp)
from sqlcipher3 import dbapi2 as sc  # noqa: E402

plain = sc.connect(path)
try:
    plain.execute("SELECT count(*) FROM sqlite_master").fetchone()
except sc.DatabaseError:
    sys.exit("The database is already encrypted (or unreadable).")
plain.execute("PRAGMA wal_checkpoint(TRUNCATE)")
plain.execute(f"ATTACH DATABASE '{tmp}' AS encrypted KEY \"x'{db._derive_hex_key(key)}'\"")
plain.execute("SELECT sqlcipher_export('encrypted')")
plain.execute("DETACH DATABASE encrypted")
plain.close()
shutil.move(path, path + ".plain.bak")
for suffix in ("-wal", "-shm"):
    if os.path.exists(path + suffix):
        os.remove(path + suffix)
shutil.move(tmp, path)
db.connect(path).execute("SELECT count(*) FROM sqlite_master").fetchone()
print("Encrypted. Plaintext copy kept at", path + ".plain.bak", "- delete it once you have verified everything.")
