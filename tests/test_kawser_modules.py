import unittest
from datetime import date, timedelta
from database import init_db
from modules.auth.services import (
    authenticate_user,
    create_user,
    delete_user,
    has_permission,
    list_users,
    update_user_role,
)
from modules.inventory.services import (
    create_batch,
    create_category,
    create_medicine,
    list_batches,
    list_medicines,
    total_valid_stock,
    update_min_stock,
)
from modules.dashboard.services import (
    get_dashboard_summary,
    get_expired_batch_alerts,
    get_low_stock_alerts,
    get_near_expiry_alerts,
)
from modules.reports.services import (
    get_daily_sales_report,
    get_monthly_sales_report,
    get_stock_and_expiry_report,
)


class TestKawserModules(unittest.TestCase):
    def setUp(self):
        self.conn = init_db(":memory:", seed_defaults=True)
        self.today = date(2026, 11, 30)
        self.today_iso = self.today.isoformat()

    def tearDown(self):
        self.conn.close()

    def test_authentication_and_rbac(self):
        admin = authenticate_user(self.conn, "admin", "admin123")
        self.assertIsNotNone(admin)
        self.assertEqual(admin["role"], "admin")
        self.assertIsNone(authenticate_user(self.conn, "admin", "wrongpass"))

        # RBAC checks
        self.assertTrue(has_permission("admin", ("admin", "manager")))
        self.assertTrue(has_permission("manager", ("admin", "manager")))
        self.assertFalse(has_permission("staff", ("admin", "manager")))

        # User CRUD
        uid = create_user(self.conn, "cashier1", "pass1234", "staff")
        update_user_role(self.conn, uid, "manager")
        users = {u["username"]: u["role"] for u in list_users(self.conn)}
        self.assertEqual(users["cashier1"], "manager")
        delete_user(self.conn, uid, admin["id"])

    def test_inventory_batches_and_alerts(self):
        cat_id = create_category(self.conn, "Analgesic")
        med_id = create_medicine(self.conn, "Napa", "Beximco", "500mg", cat_id, min_stock=20)

        # Add expired, near-expiry, and long-valid batches
        create_batch(self.conn, med_id, "B-EXP", 15, (self.today - timedelta(days=5)).isoformat(), 1.0, 2.0)
        create_batch(self.conn, med_id, "B-NEAR", 8, (self.today + timedelta(days=10)).isoformat(), 1.2, 2.5)
        create_batch(self.conn, med_id, "B-VALID", 5, (self.today + timedelta(days=180)).isoformat(), 1.2, 2.5)

        # Valid stock excludes expired batch (8 + 5 = 13 < min_stock 20)
        self.assertEqual(total_valid_stock(self.conn, med_id, today_iso=self.today_iso), 13)

        low_alerts = get_low_stock_alerts(self.conn, today_iso=self.today_iso)
        self.assertEqual(len(low_alerts), 1)
        self.assertEqual(low_alerts[0]["valid_stock"], 13)

        near_alerts = get_near_expiry_alerts(self.conn, days=30, today_iso=self.today_iso)
        self.assertEqual(len(near_alerts), 1)
        self.assertEqual(near_alerts[0]["batch_no"], "B-NEAR")

        exp_alerts = get_expired_batch_alerts(self.conn, today_iso=self.today_iso)
        self.assertEqual(len(exp_alerts), 1)
        self.assertEqual(exp_alerts[0]["batch_no"], "B-EXP")

        # Update min stock below valid stock -> low-stock alert clears
        update_min_stock(self.conn, med_id, 10)
        self.assertEqual(len(get_low_stock_alerts(self.conn, today_iso=self.today_iso)), 0)

        # Medicine search
        found = list_medicines(self.conn, search="Napa", today_iso=self.today_iso)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["expired_stock"], 15)

        # Batch listing order (FEFO)
        batches = list_batches(self.conn, medicine_id=med_id, today_iso=self.today_iso)
        self.assertEqual([b["batch_no"] for b in batches], ["B-EXP", "B-NEAR", "B-VALID"])

    def test_daily_monthly_sales_and_stock_reports(self):
        cat_id = create_category(self.conn, "Antibiotic")
        med_id = create_medicine(self.conn, "Azithro", "Square", "500mg", cat_id, min_stock=10)
        b_id = create_batch(self.conn, med_id, "AZ-01", 50, (self.today + timedelta(days=90)).isoformat(), 20.0, 35.0)
        staff = authenticate_user(self.conn, "staff", "staff123")

        # Insert a sample sale directly to verify report calculations
        cur = self.conn.execute(
            "INSERT INTO sales (user_id, date, subtotal, discount, total, customer_name) VALUES (?, ?, ?, ?, ?, ?)",
            (staff["id"], f"{self.today_iso} 14:30:00", 350.0, 20.0, 330.0, "Walk-in"),
        )
        sale_id = cur.lastrowid
        self.conn.execute(
            "INSERT INTO sale_items (sale_id, batch_id, quantity, unit_price) VALUES (?, ?, ?, ?)",
            (sale_id, b_id, 10, 35.0),
        )
        self.conn.commit()

        daily = get_daily_sales_report(self.conn, report_date=self.today_iso)
        self.assertEqual(daily["sales_count"], 1)
        self.assertEqual(daily["total_revenue"], 330.0)
        self.assertEqual(daily["total_cogs"], 200.0)
        self.assertEqual(daily["estimated_profit"], 130.0)

        monthly = get_monthly_sales_report(self.conn, year_month="2026-11")
        self.assertEqual(monthly["total_invoices"], 1)
        self.assertEqual(monthly["estimated_profit"], 130.0)

        stock_rep = get_stock_and_expiry_report(self.conn, near_expiry_days=30, today_iso=self.today_iso)
        self.assertEqual(stock_rep["total_inventory_value"], 1000.0)

        summary = get_dashboard_summary(self.conn, near_expiry_days=30, today_iso=self.today_iso)
        self.assertEqual(summary["today_sales_count"], 1)
        self.assertEqual(summary["today_revenue"], 330.0)


if __name__ == "__main__":
    unittest.main()
