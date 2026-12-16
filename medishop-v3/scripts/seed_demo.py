"""OPTIONAL demo data for presentations. Creates 3 users with RANDOM passwords (printed once), a few
medicines, suppliers and batches (one near-expiry, one expired batch). Run on an empty database only."""
import os
import secrets
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app, db  # noqa: E402
from app.auth import hash_password  # noqa: E402

app = create_app()
conn = db.connect(app.config["DATABASE"])
if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
    sys.exit("Database is not empty. Demo data was NOT added.")
today = date.today()
print("Demo accounts (save these now, they are not stored anywhere):")
uids = {}
for username, name, role in (("kawser", "Kawser Ahmed Asif", "admin"), ("joachim", "Joachim Badhon Boiragee", "manager"),
                             ("esha", "Esha Khan", "staff")):
    pw = secrets.token_urlsafe(9) + "aZ7!"  # always satisfies the password policy
    cur = conn.execute("INSERT INTO users (username, full_name, password_hash, role) VALUES (?,?,?,?)",
                       (username, name, hash_password(pw), role))
    uids[role] = cur.lastrowid
    print(f"  {role:8s} {username:8s} {pw}")
for c in ("Painkiller", "Antibiotic", "Antacid", "Vitamin"):
    conn.execute("INSERT INTO categories (name) VALUES (?)", (c,))
conn.execute("INSERT INTO suppliers (name, phone, address) VALUES ('Demo Pharma Distributors', '01700000000', 'Dhaka')")
meds = [("Paracetamol", "Paracetamol", "DemoBrand", "500mg", 1), ("Amoxicillin", "Amoxicillin", "DemoBrand", "250mg", 2),
        ("Antacid Plus", "Magnesium hydroxide", "DemoBrand", "10ml", 3)]
for i, (n, g_, b, s, cat) in enumerate(meds, start=1):
    conn.execute("INSERT INTO medicines (name, generic_name, brand, strength, category_id, min_stock) VALUES (?,?,?,?,?,10)",
                 (n, g_, b, s, cat))
batches = [(1, "P-A", 10, today + timedelta(days=200)), (1, "P-B", 40, today + timedelta(days=400)),
           (2, "A-OLD", 15, today - timedelta(days=5)), (2, "A-NEW", 5, today + timedelta(days=20)),
           (3, "X-1", 60, today + timedelta(days=300))]
for mid, bn, q, exp in batches:
    cur = conn.execute("INSERT INTO batches (medicine_id, batch_no, quantity, expiry_date, purchase_price, selling_price) "
                       "VALUES (?,?,?,?,?,?)", (mid, bn, q, exp.isoformat(), 500, 800))
    conn.execute("INSERT INTO inventory_transactions (batch_id, tx_type, quantity, balance_after, ref_type, note, user_id) "
                 "VALUES (?, 'ADJUST_IN', ?, ?, 'demo', 'Demo opening stock', ?)", (cur.lastrowid, q, q, uids["manager"]))
print("Demo data added.")
