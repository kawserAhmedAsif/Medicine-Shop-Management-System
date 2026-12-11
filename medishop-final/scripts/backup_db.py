"""Safe online backup of the SQLite database.   python scripts/backup_db.py [target.db]
Restore: stop the app, copy the backup file over instance/medishop.db, start the app."""
import os
import sqlite3
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app  # noqa: E402

src_path = create_app().config["DATABASE"]
target = sys.argv[1] if len(sys.argv) > 1 else f"medishop_backup_{datetime.now():%Y%m%d_%H%M%S}.db"
src, dst = sqlite3.connect(src_path), sqlite3.connect(target)
with dst:
    src.backup(dst)
print("Backup written to", target)
