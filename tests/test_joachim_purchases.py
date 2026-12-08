import sqlite3
import unittest
from modules.purchases.services import (
    PurchaseValidationError,
    create_supplier,
    delete_supplier,
    get_purchase_detail,
    get_purchase_summary,
    get_supplier,
    list_purchases,
    list_suppliers,
    record_purchase,
    update_supplier,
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
            CREATE TABLE suppliers (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, phone TEXT NOT NULL, address TEXT NOT NULL);
            CREATE TABLE purchases (id INTEGER PRIMARY KEY AUTOINCREMENT, supplier_id INTEGER NOT NULL, date TEXT NOT NULL, total_cost REAL NOT NULL, created_by INTEGER, FOREIGN KEY (supplier_id) REFERENCES suppliers(id) ON DELETE RESTRICT);
            CREATE TABLE purchase_items (id INTEGER PRIMARY KEY AUTOINCREMENT, purchase_id INTEGER NOT NULL, batch_id INTEGER NOT NULL, quantity INTEGER NOT NULL, unit_cost REAL NOT NULL);
            INSERT INTO users (username, password_hash, role) VALUES ('manager', 'hash', 'manager');
            '''
        )
        conn.commit()
        return conn


class TestJoachimPurchasesModule(unittest.TestCase):
    def setUp(self):
        self.conn = _create_test_db()
        self.manager_id = self.conn.execute("SELECT id FROM users WHERE username = 'manager'").fetchone()["id"]
        cat_id = self.conn.execute("INSERT INTO categories (name) VALUES ('Antibiotic')").lastrowid
        self.med_id = self.conn.execute(
            "INSERT INTO medicines (name, brand, strength, category_id, min_stock) VALUES ('Amoxil', 'Square', '500mg', ?, 10)",
            (cat_id,),
        ).lastrowid
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def test_supplier_crud_and_search(self):
        sid = create_supplier(self.conn, "Square Pharma", "01711000000", "Dhaka")
        sup = get_supplier(self.conn, sid)
        self.assertEqual(sup["name"], "Square Pharma")

        update_supplier(self.conn, sid, "Square Pharma Ltd", "01711999999", "Gazipur")
        found = list_suppliers(self.conn, search="Gazipur")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["name"], "Square Pharma Ltd")

        delete_supplier(self.conn, sid)
        self.assertIsNone(get_supplier(self.conn, sid))

    def test_purchase_creates_new_batch_and_updates_existing_batch_stock(self):
        sid = create_supplier(self.conn, "Beximco Dist", "01811000000", "Tongi")

        # 1st Purchase creates new batch AMX-01 with 40 units
        res1 = record_purchase(
            self.conn,
            supplier_id=sid,
            purchase_date="2026-11-28",
            created_by=self.manager_id,
            items=[
                {
                    "medicine_id": self.med_id,
                    "batch_no": "AMX-01",
                    "quantity": 40,
                    "expiry_date": "2027-12-31",
                    "unit_cost": 10.0,
                    "selling_price": 15.0,
                }
            ],
        )
        self.assertEqual(res1["total_cost"], 400.0)
        self.assertEqual(res1["items"][0]["batch_action"], "created")

        # 2nd Purchase for same batch AMX-01 increases stock by 25 -> 65 units
        res2 = record_purchase(
            self.conn,
            supplier_id=sid,
            purchase_date="2026-11-30",
            created_by=self.manager_id,
            items=[
                {
                    "medicine_id": self.med_id,
                    "batch_no": "AMX-01",
                    "quantity": 25,
                    "expiry_date": "2027-12-31",
                    "unit_cost": 10.5,
                    "selling_price": 16.0,
                }
            ],
        )
        self.assertEqual(res2["items"][0]["batch_action"], "updated")

        batch = self.conn.execute(
            "SELECT quantity, purchase_price, selling_price FROM batches WHERE medicine_id = ? AND batch_no = 'AMX-01'",
            (self.med_id,),
        ).fetchone()
        self.assertEqual(batch["quantity"], 65)
        self.assertEqual(batch["purchase_price"], 10.5)
        self.assertEqual(batch["selling_price"], 16.0)

        # Purchase history & detail
        history = list_purchases(self.conn, supplier_id=sid)
        self.assertEqual(len(history), 2)
        detail = get_purchase_detail(self.conn, res2["purchase_id"])
        self.assertEqual(detail["supplier_name"], "Beximco Dist")
        self.assertEqual(detail["items"][0]["current_batch_stock"], 65)

        # Supplier referenced by purchases cannot be deleted
        with self.assertRaises(PurchaseValidationError):
            delete_supplier(self.conn, sid)

    def test_invalid_purchase_item_rolls_back_transaction(self):
        sid = create_supplier(self.conn, "Incepta Dist", "01911000000", "Savar")
        with self.assertRaises(PurchaseValidationError):
            record_purchase(
                self.conn,
                supplier_id=sid,
                purchase_date="2026-11-30",
                items=[
                    {
                        "medicine_id": self.med_id,
                        "batch_no": "GOOD-01",
                        "quantity": 20,
                        "expiry_date": "2027-06-01",
                        "unit_cost": 8.0,
                        "selling_price": 12.0,
                    },
                    {
                        "medicine_id": 99999,  # non-existent medicine triggers rollback
                        "batch_no": "BAD-01",
                        "quantity": 10,
                        "expiry_date": "2027-06-01",
                        "unit_cost": 8.0,
                        "selling_price": 12.0,
                    },
                ],
            )
        # Neither purchase nor batch should exist
        self.assertEqual(len(list_purchases(self.conn)), 0)
        batch = self.conn.execute("SELECT * FROM batches WHERE batch_no = 'GOOD-01'").fetchone()
        self.assertIsNone(batch)


    def test_purchase_summary_with_filters_and_equal_costs(self):
        sid = create_supplier(
            self.conn, "Summary Test Supplier", "01700000000", "Dhaka"
        )

        for purchase_date, batch_no in [
            ("2026-11-28", "SUM-01"),
            ("2026-11-30", "SUM-02"),
        ]:
            record_purchase(
                self.conn,
                supplier_id=sid,
                purchase_date=purchase_date,
                created_by=self.manager_id,
                items=[
                    {
                        "medicine_id": self.med_id,
                        "batch_no": batch_no,
                        "quantity": 10,
                        "expiry_date": "2027-12-31",
                        "unit_cost": 5.0,
                        "selling_price": 8.0,
                    }
                ],
            )

        summary = get_purchase_summary(self.conn, supplier_id=sid)

        self.assertEqual(summary["total_purchases"], 2)
        self.assertEqual(summary["total_cost"], 100.0)
        self.assertEqual(summary["total_units"], 20)

        filtered = get_purchase_summary(
            self.conn,
            supplier_id=sid,
            start_date="2026-11-30",
            end_date="2026-11-30",
        )

        self.assertEqual(filtered["total_purchases"], 1)
        self.assertEqual(filtered["total_cost"], 50.0)
        self.assertEqual(filtered["total_units"], 10)


if __name__ == "__main__":
    unittest.main()
