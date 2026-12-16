"""Database connection helpers (sqlite3 / SQLCipher, parameterised statements only).

Encryption
----------
* DB_ENCRYPTION_KEY unset            -> plain SQLite (development default).
* DB_ENCRYPTION_KEY set + sqlcipher3 -> the whole database file is encrypted with SQLCipher.
* DB_ENCRYPTION_KEY set, no sqlcipher3 -> startup fails, unless DB_ALLOW_UNENCRYPTED=1 (explicit local fallback).
"""
import hashlib
import logging
import os
import sqlite3
from functools import lru_cache

from flask import current_app, g

SCHEMA_PATH = os.path.join(os.path.dirname(__file__), "schema.sql")
log = logging.getLogger("medishop.db")

try:  # optional dependency
    from sqlcipher3 import dbapi2 as _sqlcipher
except ImportError:  # pragma: no cover - depends on the machine
    _sqlcipher = None


def _env_flag(name):
    return os.environ.get(name, "0").strip().lower() in ("1", "true", "yes")


@lru_cache(maxsize=4)
def _derive_hex_key(passphrase):
    """Passphrase -> 256-bit raw key (hex). Hex only, so it can be placed into PRAGMA key safely."""
    raw = hashlib.pbkdf2_hmac("sha256", passphrase.encode(), b"medishop-sqlcipher-v1", 200_000, dklen=32)
    return raw.hex()


def encryption_key():
    return (os.environ.get("DB_ENCRYPTION_KEY") or "").strip()


def sqlcipher_available():
    return _sqlcipher is not None


def connect(path, key=None):
    """Open a connection. isolation_level=None -> we control BEGIN/COMMIT ourselves."""
    key = encryption_key() if key is None else key
    use_cipher = bool(key) and path != ":memory:"
    if use_cipher and _sqlcipher is None:
        if not _env_flag("DB_ALLOW_UNENCRYPTED"):
            raise RuntimeError(
                "DB_ENCRYPTION_KEY is set but 'sqlcipher3' is not installed. Install sqlcipher3-binary, "
                "or set DB_ALLOW_UNENCRYPTED=1 to run WITHOUT database encryption (local development only)."
            )
        log.warning("Database encryption requested but SQLCipher is missing: running UNENCRYPTED.")
        use_cipher = False

    if use_cipher:
        conn = _sqlcipher.connect(path, timeout=15, isolation_level=None)
        conn.execute(f"PRAGMA key = \"x'{_derive_hex_key(key)}'\"")  # hex digits only -> no injection possible
        try:
            conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except Exception as exc:  # wrong key, or an existing plaintext database
            conn.close()
            raise RuntimeError(
                "Cannot open the database with DB_ENCRYPTION_KEY (wrong key, or the file is not yet encrypted - "
                "run scripts/encrypt_db.py)."
            ) from exc
    else:
        conn = sqlite3.connect(path, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row if not use_cipher else _sqlcipher.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    conn.execute("PRAGMA secure_delete = ON")
    if path != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


# Columns added after the first release: (table, column, DDL). Applied to databases created earlier.
_MIGRATIONS = (
    ("sales", "tax", "ALTER TABLE sales ADD COLUMN tax INTEGER NOT NULL DEFAULT 0 CHECK (tax >= 0)"),
    ("sales", "payment_method",
     "ALTER TABLE sales ADD COLUMN payment_method TEXT NOT NULL DEFAULT 'cash' "
     "CHECK (payment_method IN ('cash','card','mobile'))"),
)


_MIGRATIONS += (
    ("sales", "customer_id", "ALTER TABLE sales ADD COLUMN customer_id INTEGER REFERENCES customers(id)"),
    ("sales", "discount_category", "ALTER TABLE sales ADD COLUMN discount_category TEXT"),
    ("sales", "discount_pct_bp", "ALTER TABLE sales ADD COLUMN discount_pct_bp INTEGER NOT NULL DEFAULT 0"),
    ("medicines", "manufacturer_id",
     "ALTER TABLE medicines ADD COLUMN manufacturer_id INTEGER REFERENCES pharmaceutical_manufacturers(id)"),
    ("medicines", "dosage_form", "ALTER TABLE medicines ADD COLUMN dosage_form TEXT"),
    ("medicines", "barcode", "ALTER TABLE medicines ADD COLUMN barcode TEXT"),
    ("medicines", "sku", "ALTER TABLE medicines ADD COLUMN sku TEXT"),
    ("medicines", "description", "ALTER TABLE medicines ADD COLUMN description TEXT"),
    ("medicines", "storage_instructions", "ALTER TABLE medicines ADD COLUMN storage_instructions TEXT"),
    ("medicines", "rx_required", "ALTER TABLE medicines ADD COLUMN rx_required INTEGER NOT NULL DEFAULT 0"),
)
_POST_MIGRATION_SQL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_medicines_barcode ON medicines(barcode) WHERE barcode IS NOT NULL",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_medicines_sku ON medicines(sku) WHERE sku IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_medicines_manufacturer ON medicines(manufacturer_id)",
    "CREATE INDEX IF NOT EXISTS idx_sales_customer ON sales(customer_id)",
)


def init_schema(conn):
    with open(SCHEMA_PATH, encoding="utf-8") as fh:
        conn.executescript(fh.read())
    for table, column, ddl in _MIGRATIONS:  # table/column/ddl are constants defined above
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in cols:
            conn.execute(ddl)
    for stmt in _POST_MIGRATION_SQL:
        conn.execute(stmt)
    from .seed import seed_defaults  # local import: seed.py needs nothing from here, but keeps import order simple
    seed_defaults(conn)
