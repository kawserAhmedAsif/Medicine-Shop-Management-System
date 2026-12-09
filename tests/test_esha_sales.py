import sqlite3
import unittest
from datetime import date, timedelta
from modules.sales.services import (
    SaleValidationError,
    allocate_fefo_batches,
    calculate_bill,
    complete_sale,
    get_invoice,
    list_sales,
    search_sellable_medicines,
)


def _create_test_db():
    '''Use shared database.init_db when integrated, or identical agreed schema standalone.'''
    try:
        from database import init_db
        return init_db(":memory:", seed_defaults=True)
    except ImportError:
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(
            '''
            PRAGMA foreign_keys = ON;
            CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, role TEXT NOT NULL, created_at TEXT DEFAULT (datetime('now')));
            CREATE TABLE categories (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL);
            CREATE TABLE medicines (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, brand TEXT NOT NULL, strength TEXT NOT NULL, category_id INTEGER NOT NULL, min_stock INTEGER NOT NULL DEFAULT 10);
            CREATE TABLE batches (id INTEGER PRIMARY KEY AUTOINCREMENT, medicine_id INTEGER NOT NULL, batch_no TEXT NOT NULL, quantity INTEGER NOT NULL DEFAULT 0 CHECK(quantity >= 0), expiry_date TEXT NOT NULL, purchase_price REAL NOT NULL, selling_price REAL NOT NULL, UNIQUE(medicine_id, batch_no));
            CREATE TABLE sales (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, date TEXT NOT NULL, subtotal REAL NOT NULL, discount REAL NOT NULL, total REAL NOT NULL, customer_name TEXT NOT NULL);
            CREATE TABLE sale_items (id INTEGER PRIMARY KEY AUTOINCREMENT, sale_id INTEGER NOT NULL, batch_id INTEGER NOT NULL, quantity INTEGER NOT NULL, unit_price REAL NOT NULL);
            INSERT INTO users (username, password_hash, role) VALUES ('staff', 'hash', 'staff');
            '''
        )
        conn.commit()
        return conn


class TestEshaSalesModule(unittest.TestCase):
    def setUp(self):
        self.conn = _create_test_db()
        self.today = date(2026, 11, 30)
        self.today_iso = self.today.isoformat()
        self.staff_id = self.conn.execute("SELECT id FROM users WHERE username = 'staff'").fetchone()["id"]

        # Seed category & medicines
        cat_id = self.conn.execute("INSERT INTO categories (name) VALUES ('Painkiller')").lastrowid
        self.med_a = self.conn.execute(
            "INSERT INTO medicines (name, brand, strength, category_id, min_stock) VALUES ('Napa', 'Beximco', '500mg', ?, 10)",
            (cat_id,),
        ).lastrowid
        self.med_b = self.conn.execute(
            "INSERT INTO medicines (name, brand, strength, category_id, min_stock) VALUES ('Seclo', 'Square', '20mg', ?, 10)",
            (cat_id,),
        ).lastrowid
        self.med_expired = self.conn.execute(
            "INSERT INTO medicines (name, brand, strength, category_id, min_stock) VALUES ('OldMed', 'Acme', '100mg', ?, 5)",
            (cat_id,),
        ).lastrowid

        # Batches for Napa: expired (50), Batch A (10, Mar 2027), Batch B (20, Aug 2027)
        self.conn.execute(
            "INSERT INTO batches (medicine_id, batch_no, quantity, expiry_date, purchase_price, selling_price) VALUES (?, 'EXP-1', 50, '2026-10-01', 1.0, 2.0)",
            (self.med_a,),
        )
        self.batch_a1 = self.conn.execute(
            "INSERT INTO batches (medicine_id, batch_no, quantity, expiry_date, purchase_price, selling_price) VALUES (?, 'BATCH-A', 10, '2027-03-01', 1.5, 3.0)",
            (self.med_a,),
        ).lastrowid
        self.batch_a2 = self.conn.execute(
            "INSERT INTO batches (medicine_id, batch_no, quantity, expiry_date, purchase_price, selling_price) VALUES (?, 'BATCH-B', 20, '2027-08-01', 1.5, 4.0)",
            (self.med_a,),
        ).lastrowid

        # Batch for Seclo
        self.batch_b1 = self.conn.execute(
            "INSERT INTO batches (medicine_id, batch_no, quantity, expiry_date, purchase_price, selling_price) VALUES (?, 'SEC-01', 15, '2027-06-01', 5.0, 8.0)",
            (self.med_b,),
        ).lastrowid

        # Only expired batch for OldMed
        self.conn.execute(
            "INSERT INTO batches (medicine_id, batch_no, quantity, expiry_date, purchase_price, selling_price) VALUES (?, 'OLD-01', 30, '2026-01-15', 2.0, 5.0)",
            (self.med_expired,),
        )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()


    def _seed_sales_history(self):
        records = [
            ("2026-11-28 09:30:00", "Rahim Ahmed", 100.0),
            ("2026-11-29 14:15:00", "Karim Uddin", 200.0),
            ("2026-11-30 18:45:00", "Nusrat Jahan", 300.0),
        ]

        sale_ids = []
        for sale_date, customer, total in records:
            cursor = self.conn.execute(
                """
                INSERT INTO sales
                    (user_id, date, subtotal, discount, total, customer_name)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (self.staff_id, sale_date, total, 0, total, customer),
            )
            sale_ids.append(cursor.lastrowid)

        self.conn.commit()
        return sale_ids

    def test_sales_history_search_by_customer_is_case_insensitive(self):
        self._seed_sales_history()

        results = list_sales(self.conn, search="rAhIm")

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["customer_name"], "Rahim Ahmed")

    def test_sales_history_search_by_invoice_id(self):
        sale_ids = self._seed_sales_history()

        results = list_sales(self.conn, search=str(sale_ids[1]))

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["id"], sale_ids[1])

    def test_sales_history_inclusive_date_filter(self):
        self._seed_sales_history()

        results = list_sales(
            self.conn,
            start_date="2026-11-29",
            end_date="2026-11-30",
        )

        self.assertEqual(len(results), 2)
        self.assertEqual(
            [row["customer_name"] for row in results],
            ["Nusrat Jahan", "Karim Uddin"],
        )

    def test_sales_history_combines_search_and_date_filters(self):
        self._seed_sales_history()

        results = list_sales(
            self.conn,
            search="Karim",
            start_date="2026-11-29",
            end_date="2026-11-30",
        )

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["customer_name"], "Karim Uddin")

    def test_sales_history_rejects_invalid_date(self):
        with self.assertRaises(ValueError):
            list_sales(self.conn, start_date="2026-13-40")

    def test_sales_history_rejects_reversed_date_range(self):
        with self.assertRaises(ValueError):
            list_sales(
                self.conn,
                start_date="2026-11-30",
                end_date="2026-11-29",
            )

    def test_expired_batch_is_blocked(self):
        with self.assertRaises(SaleValidationError) as ctx:
            complete_sale(
                self.conn,
                self.staff_id,
                [{"medicine_id": self.med_expired, "quantity": 1}],
                today_iso=self.today_iso,
            )
        self.assertIn("expired", str(ctx.exception).lower())

    def test_insufficient_valid_stock_is_rejected_and_rolls_back(self):
        # Valid stock for Napa is 10 + 20 = 30 (the 50 expired units must NOT count)
        with self.assertRaises(SaleValidationError):
            complete_sale(
                self.conn,
                self.staff_id,
                [
                    {"medicine_id": self.med_b, "quantity": 5},   # valid item first
                    {"medicine_id": self.med_a, "quantity": 35},  # exceeds valid stock (30)
                ],
                today_iso=self.today_iso,
            )
        # Verify complete rollback: Seclo stock untouched & no sale rows saved
        seclo_qty = self.conn.execute("SELECT quantity FROM batches WHERE id = ?", (self.batch_b1,)).fetchone()["quantity"]
        self.assertEqual(seclo_qty, 15)
        self.assertEqual(len(list_sales(self.conn)), 0)

    def test_fefo_multi_batch_and_multi_medicine_sale_with_discount_and_invoice(self):
        # Buy 15 units of Napa (10 from BATCH-A @ 3.0 + 5 from BATCH-B @ 4.0 = 50.0)
        # + 5 units of Seclo (5 from SEC-01 @ 8.0 = 40.0) => Subtotal = 90.0
        # 10% discount => Discount = 9.0 => Final Total = 81.0
        result = complete_sale(
            self.conn,
            self.staff_id,
            [
                {"medicine_id": self.med_a, "quantity": 15},
                {"medicine_id": self.med_b, "quantity": 5},
            ],
            discount_value=10,
            discount_type="percent",
            customer_name="Rahim",
            today_iso=self.today_iso,
        )
        self.assertEqual(result["subtotal"], 90.0)
        self.assertEqual(result["discount"], 9.0)
        self.assertEqual(result["total"], 81.0)

        # Verify FEFO stock reduction
        qty_a1 = self.conn.execute("SELECT quantity FROM batches WHERE id = ?", (self.batch_a1,)).fetchone()["quantity"]
        qty_a2 = self.conn.execute("SELECT quantity FROM batches WHERE id = ?", (self.batch_a2,)).fetchone()["quantity"]
        qty_b1 = self.conn.execute("SELECT quantity FROM batches WHERE id = ?", (self.batch_b1,)).fetchone()["quantity"]
        self.assertEqual(qty_a1, 0)
        self.assertEqual(qty_a2, 15)
        self.assertEqual(qty_b1, 10)

        # Verify printable invoice data
        inv = get_invoice(self.conn, result["sale_id"])
        self.assertIsNotNone(inv)
        self.assertEqual(inv["customer_name"], "Rahim")
        self.assertEqual(len(inv["items"]), 3)  # 2 FEFO batches for Napa + 1 for Seclo
        self.assertEqual(inv["items"][0]["batch_no"], "BATCH-A")
        self.assertEqual(inv["items"][1]["batch_no"], "BATCH-B")

    def test_medicine_search_excludes_expired_from_valid_stock(self):
        results = search_sellable_medicines(self.conn, query="Napa", today_iso=self.today_iso)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["valid_stock"], 30)
        self.assertEqual(results[0]["earliest_expiry"], "2027-03-01")
        self.assertEqual(results[0]["unit_price"], 3.0)


if __name__ == "__main__":
    unittest.main()
