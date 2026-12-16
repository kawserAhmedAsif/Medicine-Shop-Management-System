"""Create (or upgrade) the database schema.   python scripts/init_db.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app, db  # noqa: E402

app = create_app()
conn = db.connect(app.config["DATABASE"])
db.init_schema(conn)
conn.close()
print("Database ready:", app.config["DATABASE"])
