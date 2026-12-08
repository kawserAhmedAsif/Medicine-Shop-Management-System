"""Business-rule tests: FEFO, expiry, stock, purchases, transactions, concurrency, money."""
import threading
import unittest
from datetime import timedelta

from app import db
from app.services import (ValidationError, adjust_stock, create_purchase, create_sale, dashboard_stats, expiry_batches,
                          low_stock_medicines, parse_money, sales_report)
from tests.helpers import AppTestCase


class TestDatabase(AppTestCase):
    def test_database_connection_and_tables(self):
        names = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in ("users", "roles", "medicines", "batches", "suppliers", "purchases", "purchase_items", "sales",
                  "sale_items", "inventory_transactions", "activity_logs", "categories"):
            self.assertIn(t, names)

    def test_constraints_reject_negative_stock(self):
        mid = self.add_medicine()
        bid = self.add_batch(mid, "B1", 5, 100)
        with self.assertRaises(Exception):
            self.conn.execute("UPDATE batches SET quantity=-1 WHERE id=?", (bid,))


class TestSales(AppTestCase):
    def setUp(self):
        super().setUp()
        self.mid = self.add_medicine()
        self.a = self.add_batch(self.mid, "A", 10, 30)   # earlier expiry
        self.b = self.add_batch(self.mid, "B", 20, 200)

    def sale(self, qty, discount=0):
        return create_sale(self.conn, self.users["staff"], [{"medicine_id": self.mid, "quantity": qty}], discount)

    def test_fefo_takes_earliest_batch_then_next(self):
        sid, inv = self.sale(15)
        self.assertEqual(self.stock(self.a), 0)
        self.assertEqual(self.stock(self.b), 15)
        items = self.conn.execute("SELECT batch_id, quantity FROM sale_items WHERE sale_id=? ORDER BY id", (sid,)).fetchall()
        self.assertEqual([(i[0], i[1]) for i in items], [(self.a, 10), (self.b, 5)])
        self.assertTrue(inv.startswith("INV-"))

    def test_expired_batch_never_sold(self):
        self.conn.execute("UPDATE batches SET expiry_date=? WHERE id=?", ((self.today - timedelta(days=1)).isoformat(), self.a))
        self.sale(5)
        self.assertEqual(self.stock(self.a), 10)       # untouched
        self.assertEqual(self.stock(self.b), 15)

    def test_only_expired_stock_rejected(self):
        self.conn.execute("UPDATE batches SET expiry_date=?", ((self.today - timedelta(days=1)).isoformat(),))
        with self.assertRaises(ValidationError):
            self.sale(1)

    def test_insufficient_stock_rejected_and_nothing_changes(self):
        with self.assertRaises(ValidationError):
            self.sale(31)
        self.assertEqual((self.stock(self.a), self.stock(self.b)), (10, 20))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0], 0)

    def test_partial_failure_rolls_back_everything(self):
        m2 = self.add_medicine("Other")
        self.add_batch(m2, "O1", 1, 100)
        with self.assertRaises(ValidationError):
            create_sale(self.conn, self.users["staff"], [{"medicine_id": self.mid, "quantity": 5}, {"medicine_id": m2, "quantity": 9}])
        self.assertEqual(self.stock(self.a), 10)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM inventory_transactions").fetchone()[0], 0)

    def test_totals_discount_and_invoice_unique(self):
        sid, inv = self.sale(3, discount=500)
        row = self.conn.execute("SELECT subtotal, discount, total FROM sales WHERE id=?", (sid,)).fetchone()
        self.assertEqual(tuple(row), (3000, 500, 2500))
        _, inv2 = self.sale(1)
        self.assertNotEqual(inv, inv2)

    def test_invalid_inputs(self):
        for qty in (0, -3, "abc", 1.5 * 0 + 10**9):
            with self.assertRaises(ValidationError):
                self.sale(qty)
        with self.assertRaises(ValidationError):
            self.sale(1, discount=999999)     # discount larger than subtotal
        with self.assertRaises(ValidationError):
            create_sale(self.conn, 1, [], 0)

    def test_inventory_transactions_recorded(self):
        self.sale(12)
        rows = self.conn.execute("SELECT tx_type, quantity, balance_after FROM inventory_transactions ORDER BY id").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("SALE", 10, 0), ("SALE", 2, 18)])

    def test_money_is_decimal_safe(self):
        self.assertEqual(parse_money("0.1") + parse_money("0.2"), parse_money("0.3"))
        self.assertEqual(parse_money("19.995"), 2000)
        for bad in ("-1", "abc", "nan", "inf", ""):
            with self.assertRaises(ValidationError):
                parse_money(bad, "x")


class TestConcurrency(AppTestCase):
    def test_concurrent_sales_never_oversell(self):
        mid = self.add_medicine()
        bid = self.add_batch(mid, "C", 10, 100)
        results = []

        def worker():
            conn = db.connect(self.db_path)
            try:
                create_sale(conn, self.users["staff"], [{"medicine_id": mid, "quantity": 4}])
                results.append("ok")
            except ValidationError:
                results.append("rejected")
            finally:
                conn.close()

        threads = [threading.Thread(target=worker) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(results.count("ok"), 2)        # 10 units / 4 = 2 sales only
        self.assertEqual(self.stock(bid), 2)
        self.assertGreaterEqual(self.stock(bid), 0)
        invs = [r[0] for r in self.conn.execute("SELECT invoice_no FROM sales")]
        self.assertEqual(len(invs), len(set(invs)))


class TestPurchases(AppTestCase):
    def setUp(self):
        super().setUp()
        self.mid = self.add_medicine()
        self.sup = self.add_supplier()
        self.exp = (self.today + timedelta(days=300)).isoformat()

    def item(self, **kw):
        d = {"medicine_id": self.mid, "batch_no": "N1", "expiry_date": self.exp, "quantity": "20", "unit_cost": "5.50", "selling_price": "8"}
        d.update(kw)
        return d

    def test_purchase_creates_batch_and_total(self):
        pid = create_purchase(self.conn, self.users["manager"], self.sup, [self.item()])
        self.assertEqual(self.conn.execute("SELECT total_cost FROM purchases WHERE id=?", (pid,)).fetchone()[0], 11000)
        self.assertEqual(self.conn.execute("SELECT quantity FROM batches WHERE batch_no='N1'").fetchone()[0], 20)

    def test_purchase_adds_to_existing_batch(self):
        create_purchase(self.conn, 1, self.sup, [self.item()])
        create_purchase(self.conn, 1, self.sup, [self.item(quantity="5")])
        self.assertEqual(self.conn.execute("SELECT quantity FROM batches WHERE batch_no='N1'").fetchone()[0], 25)

    def test_failed_purchase_saves_nothing(self):
        bad = self.item(batch_no="N2", expiry_date=(self.today - timedelta(days=1)).isoformat())
        with self.assertRaises(ValidationError):
            create_purchase(self.conn, 1, self.sup, [self.item(), bad])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM purchases").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM batches").fetchone()[0], 0)
        # failure inside the transaction (second line has unknown medicine) also rolls back line one
        with self.assertRaises(ValidationError):
            create_purchase(self.conn, 1, self.sup, [self.item(), self.item(medicine_id=9999, batch_no="Z")])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM batches").fetchone()[0], 0)

    def test_purchase_validation(self):
        for bad in ({"quantity": "0"}, {"quantity": "-2"}, {"unit_cost": "-1"}, {"expiry_date": "2020-13-45"}, {"batch_no": ""}):
            with self.assertRaises(ValidationError):
                create_purchase(self.conn, 1, self.sup, [self.item(**bad)])
        with self.assertRaises(ValidationError):
            create_purchase(self.conn, 1, 9999, [self.item()])

    def test_stock_adjust_never_negative(self):
        bid = self.add_batch(self.mid, "S", 5, 100)
        adjust_stock(self.conn, 1, bid, "in", 3, "found")
        self.assertEqual(self.stock(bid), 8)
        with self.assertRaises(ValidationError):
            adjust_stock(self.conn, 1, bid, "out", 9, "x")
        with self.assertRaises(ValidationError):
            adjust_stock(self.conn, 1, bid, "out", 1, "")      # reason required
        self.assertEqual(self.stock(bid), 8)


class TestAlertsAndReports(AppTestCase):
    def test_low_stock_expiry_alerts_and_reports(self):
        mid = self.add_medicine(min_stock=10)
        self.add_batch(mid, "OLD", 4, -3)
        self.add_batch(mid, "SOON", 6, 10)
        self.add_batch(mid, "LATER", 3, 300)
        low = low_stock_medicines(self.conn)
        self.assertEqual(len(low), 1)
        self.assertEqual(low[0]["valid_stock"], 9)          # expired batch excluded
        expired, near = expiry_batches(self.conn, 30)
        self.assertEqual([b["batch_no"] for b in expired], ["OLD"])
        self.assertEqual([b["batch_no"] for b in near], ["SOON"])
        create_sale(self.conn, self.users["staff"], [{"medicine_id": mid, "quantity": 2}], 100)
        stats = dashboard_stats(self.conn)
        self.assertEqual(stats["total_sales"], 1)
        self.assertEqual(stats["total_revenue"], 1900)
        rep = sales_report(self.conn, "daily", (self.today - timedelta(days=1)).isoformat(), self.today.isoformat())
        self.assertEqual(rep[0]["revenue"], 1900)
        self.assertEqual(rep[0]["est_profit"], 2 * (1000 - 600) - 100)
        for p in ("weekly", "monthly"):
            self.assertEqual(sales_report(self.conn, p, "2000-01-01", "2100-01-01")[0]["invoices"], 1)


if __name__ == "__main__":
    unittest.main()
