import os
import shutil
import tempfile
import unittest
from datetime import date, timedelta

from app import create_app, db
from app.auth import hash_password

PW = "Passw0rd!x"


class AppTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmp, "test.db")
        self.app = create_app({"TESTING": True, "DATABASE": self.db_path, "RATE_LIMIT_ENABLED": False,
                               "SECRET_KEY": "test-key"})
        self.conn = db.connect(self.db_path)
        self.users = {}
        for role in ("super_admin", "admin", "manager", "staff"):
            cur = self.conn.execute("INSERT INTO users (username, full_name, password_hash, role) VALUES (?,?,?,?)",
                                    (role, role.title() + " User", hash_password(PW), role))
            self.users[role] = cur.lastrowid
        self.today = date.today()

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- helpers
    def token(self, client):
        client.get("/login")
        with client.session_transaction() as s:
            return s["csrf"]

    def client_for(self, role=None):
        c = self.app.test_client()
        if role:
            r = c.post("/login", data={"username": role, "password": PW, "csrf_token": self.token(c)})
            assert r.status_code == 302, r.status_code
        return c

    def post(self, client, url, data=None, **kw):
        with client.session_transaction() as s:
            tok = s.get("csrf")
        if tok is None:
            tok = self.token(client)
        d = dict(data or {})
        d["csrf_token"] = tok
        return client.post(url, data=d, **kw)

    def add_medicine(self, name="Paracetamol", min_stock=10):
        return self.conn.execute("INSERT INTO medicines (name, brand, strength, min_stock) VALUES (?, 'B', '500mg', ?)",
                                 (name, min_stock)).lastrowid

    def add_batch(self, mid, batch_no, qty, days, price=1000, cost=600):
        exp = (self.today + timedelta(days=days)).isoformat()
        return self.conn.execute(
            "INSERT INTO batches (medicine_id, batch_no, quantity, expiry_date, purchase_price, selling_price) VALUES (?,?,?,?,?,?)",
            (mid, batch_no, qty, exp, cost, price)).lastrowid

    def add_supplier(self, name="Sup One"):
        return self.conn.execute("INSERT INTO suppliers (name) VALUES (?)", (name,)).lastrowid

    def stock(self, bid):
        return self.conn.execute("SELECT quantity FROM batches WHERE id=?", (bid,)).fetchone()[0]
