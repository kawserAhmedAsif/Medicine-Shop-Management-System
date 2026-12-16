"""Excel exports, RBAC on exports, audit trail, password policy, encrypted backups/DB, SQL-safety audit, POS extras."""
import ast
import io
import os
import sqlite3
import time
import unittest
from decimal import Decimal

from openpyxl import load_workbook

from app import db
from app.services import ValidationError, create_sale, validate_password
from tests.helpers import PW, AppTestCase


class ExportBase(AppTestCase):
    def seed(self):
        self.mid = self.add_medicine("Napa")
        self.bid = self.add_batch(self.mid, "B1", 100, 400, price=1000, cost=600)
        self.sup = self.add_supplier("MedSupply Ltd")
        create_sale(self.conn, self.users["manager"], [{"medicine_id": self.mid, "quantity": 3}], 500, "Rahim")
        create_sale(self.conn, self.users["manager"], [{"medicine_id": self.mid, "quantity": 2}], 0, "", payment_method="card")
        self.conn.execute("INSERT INTO purchases (supplier_id, user_id, total_cost) VALUES (?,?,?)", (self.sup, self.users["manager"], 60000))
        pid = self.conn.execute("SELECT id FROM purchases").fetchone()[0]
        self.conn.execute("INSERT INTO purchase_items (purchase_id, batch_id, quantity, unit_cost) VALUES (?,?,?,?)", (pid, self.bid, 100, 600))

    def wb(self, client, url):
        r = client.get(url)
        self.assertEqual(r.status_code, 200, r.data[:200])
        self.assertIn("spreadsheetml", r.headers["Content-Type"])
        self.assertIn("attachment", r.headers["Content-Disposition"])
        return load_workbook(io.BytesIO(r.data))  # formulas kept as text


class TestExports(ExportBase):
    def test_all_four_exports_open_and_are_styled(self):
        self.seed()
        c = self.client_for("manager")
        for kind in ("sales", "inventory", "purchases", "profit-loss"):
            wb = self.wb(c, f"/reports/export/{kind}")
            self.assertEqual(wb.sheetnames[0], wb.worksheets[0].title)
            self.assertGreaterEqual(len(wb.sheetnames), 2, kind)
            for ws in wb.worksheets[1:]:
                hdr = next(r for r in ws.iter_rows() if r[0].fill.fgColor.rgb in ("000F766E", "FF0F766E") or r[0].font.bold and r[0].fill.fill_type)
                self.assertTrue(hdr[0].font.bold)
                self.assertIsNotNone(ws.freeze_panes)

    def test_sales_totals_are_formulas_and_correct(self):
        self.seed()
        wb = self.wb(self.client_for("manager"), "/reports/export/sales")
        inv = wb["Invoices"]
        formulas = [c.value for row in inv.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("=")]
        self.assertTrue(any(f.startswith("=SUM(F") for f in formulas))
        self.assertTrue(any(f.startswith("=F") and "-G" in f for f in formulas))   # total = subtotal - discount + tax
        summary = {r[0].value: r[1].value for r in wb["Summary"].iter_rows(min_row=1) if r[0].value}
        self.assertTrue(summary["Invoices"].startswith("=COUNTA(Invoices!"))
        # money is a number (BDT), not paisa: 3 x 10.00 = 30.00
        values = [c.value for row in inv.iter_rows(min_row=1) for c in row if isinstance(c.value, (int, float))]
        self.assertIn(30, values)

    def test_bad_filters_redirect_with_message(self):
        c = self.client_for("manager")
        for q in ("start_date=2026-02-31", "start_date=2026-05-02&end_date=2026-05-01", "category=abc", "category=99999"):
            r = c.get("/reports/export/sales?" + q)
            self.assertEqual(r.status_code, 302, q)
        self.assertEqual(c.get("/reports/export/unknown").status_code, 404)

    def test_category_filter_limits_rows(self):
        self.seed()
        cat = self.conn.execute("INSERT INTO categories (name) VALUES ('Tablet')").lastrowid
        other = self.conn.execute("INSERT INTO categories (name) VALUES ('Syrup')").lastrowid
        self.conn.execute("UPDATE medicines SET category_id=? WHERE id=?", (cat, self.mid))
        c = self.client_for("manager")
        rows = lambda wb: [r for r in wb["Line items"].iter_rows(values_only=True) if r[4] == "Napa"]
        self.assertEqual(len(rows(self.wb(c, f"/reports/export/sales?category={cat}"))), 2)
        self.assertEqual(len(rows(self.wb(c, f"/reports/export/sales?category={other}"))), 0)

    def test_rbac_only_admin_and_manager(self):
        self.seed()
        self.assertEqual(self.client_for("staff").get("/reports/export/sales").status_code, 403)
        self.assertEqual(self.client_for().get("/reports/export/sales").status_code, 302)
        self.assertEqual(self.client_for("admin").get("/reports/export/inventory").status_code, 200)

    def test_formula_injection_is_neutralised(self):
        mid = self.add_medicine('=HYPERLINK("http://evil.example","click")')
        self.add_batch(mid, "@SUM(1)", 5, 300)
        wb = self.wb(self.client_for("manager"), "/reports/export/inventory")
        cells = [c for ws in wb.worksheets for row in ws.iter_rows() for c in row if isinstance(c.value, str) and "HYPERLINK" in c.value]
        self.assertTrue(cells)
        for cell in cells:
            self.assertEqual(cell.data_type, "s")  # stored as text, never evaluated

    def test_export_is_audited_with_ip(self):
        self.seed()
        self.client_for("manager").get("/reports/export/purchases?supplier=%d" % self.sup)
        row = self.conn.execute("SELECT action, details, ip_address, user_id FROM activity_logs WHERE action='REPORT_EXPORTED'").fetchone()
        self.assertIsNotNone(row)
        self.assertIn("purchases", row["details"]); self.assertEqual(row["user_id"], self.users["manager"])
        self.assertTrue(row["ip_address"])

    def test_audit_log_export_admin_only(self):
        self.assertEqual(self.client_for("manager").get("/logs/export").status_code, 403)
        wb = self.wb(self.client_for("admin"), "/logs/export")
        self.assertEqual(wb.sheetnames, ["Audit log"])

    def test_export_buttons_rendered_by_role(self):
        self.seed()
        m, s = self.client_for("manager"), self.client_for("staff")
        for url in ("/dashboard", "/sales", "/medicines", "/purchases", "/reports"):
            self.assertIn(b"/reports/export/", m.get(url).data, url)
        for url in ("/dashboard", "/sales", "/medicines"):
            self.assertNotIn(b"/reports/export/", s.get(url).data, url)


class TestAuditAndPolicy(AppTestCase):
    def test_price_change_logged(self):
        mid = self.add_medicine(); bid = self.add_batch(mid, "B", 10, 300)
        c = self.client_for("manager")
        exp = (self.today.replace(year=self.today.year + 2)).isoformat()
        r = self.post(c, f"/batches/{bid}/edit", {"expiry_date": exp, "purchase_price": "7.00", "selling_price": "12.00"})
        self.assertIn(r.status_code, (302, 200))
        row = self.conn.execute("SELECT details FROM activity_logs WHERE action='PRICE_CHANGED'").fetchone()
        self.assertIsNotNone(row); self.assertIn("sell 1000->1200", row["details"])

    def test_failed_login_and_lockout_logged_with_ip(self):
        c = self.app.test_client()
        for _ in range(5):
            self.post(c, "/login", {"username": "staff", "password": "bad"})
        actions = {r[0] for r in self.conn.execute("SELECT action FROM activity_logs")}
        self.assertIn("LOGIN_FAILED", actions); self.assertIn("ACCOUNT_LOCKED", actions)
        self.assertTrue(self.conn.execute("SELECT ip_address FROM activity_logs WHERE action='LOGIN_FAILED'").fetchone()[0])

    def test_password_policy(self):
        for bad in ("short1!A", "alllowercase1!", "ALLUPPERCASE1!", "NoDigitsHere!!", "NoSymbol12345", "aaaaAAAA11!!", "Passw0rd"):
            with self.assertRaises(ValidationError, msg=bad):
                validate_password(bad)
        with self.assertRaises(ValidationError):
            validate_password("Rahim-Pharma9!", "rahim")
        validate_password("Tr1cky-Phrase!")

    def test_session_cookie_flags_and_absolute_timeout(self):
        c = self.client_for("manager")
        self.assertEqual(c.get("/dashboard").status_code, 200)
        with c.session_transaction() as s:
            s["login_at"] = int(time.time()) - 13 * 3600
        self.assertEqual(c.get("/dashboard").status_code, 302)  # 12h hard cap exceeded

    def test_rbac_decorators_exist(self):
        from app import auth
        self.assertTrue(callable(auth.admin_required) and callable(auth.pharmacist_required))
        c = self.client_for("staff")
        self.assertEqual(c.get("/users").status_code, 403); self.assertEqual(c.get("/logs").status_code, 403)
        self.assertEqual(self.client_for("manager").get("/logs").status_code, 403)
        self.assertEqual(self.client_for("admin").get("/logs?action=LOGIN").status_code, 200)

    def test_csrf_required_on_sale_api(self):
        c = self.client_for("manager")
        r = c.post("/api/sales", json={"items": []})  # no X-CSRF-Token header
        self.assertIn(r.status_code, (400, 403))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0], 0)


class TestPOSExtras(AppTestCase):
    def test_tax_and_payment_method(self):
        mid = self.add_medicine(); self.add_batch(mid, "B", 50, 400, price=1000)
        sid, _ = create_sale(self.conn, self.users["staff"], [{"medicine_id": mid, "quantity": 10}], 1000,
                             payment_method="mobile", tax_percent=Decimal("5"))
        row = self.conn.execute("SELECT subtotal, discount, tax, total, payment_method FROM sales WHERE id=?", (sid,)).fetchone()
        self.assertEqual(tuple(row), (10000, 1000, 450, 9450, "mobile"))
        with self.assertRaises(ValidationError):
            create_sale(self.conn, self.users["staff"], [{"medicine_id": mid, "quantity": 1}], payment_method="bitcoin")

    def test_search_api_exposes_fefo_batch(self):
        mid = self.add_medicine("Napa"); self.add_batch(mid, "LATE", 5, 500); self.add_batch(mid, "SOON", 5, 60)
        data = self.client_for("staff").get("/api/medicines/search?q=Napa").get_json()
        self.assertEqual(data["results"][0]["batch_no"], "SOON")

    def test_pages_render_for_each_role(self):
        mid = self.add_medicine(); self.add_batch(mid, "B", 3, 10)
        for role in ("admin", "manager", "staff"):
            c = self.client_for(role)
            for url in ("/dashboard", "/medicines", "/medicines?page=99", "/sales"):
                self.assertEqual(c.get(url).status_code, 200, (role, url))
        m = self.client_for("manager")
        self.assertEqual(m.get("/purchases?q=abc").status_code, 200)
        self.assertEqual(m.get("/sales/new").status_code, 200)
        self.assertIn(b"critical", self.client_for("staff").get("/medicines").data.lower())


class TestDatabaseSecurity(AppTestCase):
    def test_pragmas_on_every_connection(self):
        conn = db.connect(self.db_path)
        self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
        conn.close()

    def test_all_dynamic_sql_is_allow_listed(self):
        """Only these functions may build SQL text dynamically; each uses constants/whitelists, values are always '?'-bound."""
        allowed = {"sales_report", "expiry_batches", "init_schema", "_name_of", "export_sales_lines", "export_purchases",
                   "export_purchase_lines", "export_batches", "export_inventory", "_log_rows", "purchases", "medicines",
                   "low_stock_medicines", "api_search", "sales_list", "inventory_report", "purchase_report", "manufacturers", "customers",
                   "add_restriction", "inbox",
                   "medicine_detail", "connect"}  # connect(): PRAGMA key uses a hex-only derived key
        base = os.path.dirname(db.__file__)
        offenders = []
        for fn in os.listdir(base):
            if not fn.endswith(".py"):
                continue
            tree = ast.parse(open(os.path.join(base, fn), encoding="utf-8").read())
            for func in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
                for call in [n for n in ast.walk(func) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") in ("execute", "executescript")]:
                    arg = call.args[0] if call.args else None
                    dynamic = isinstance(arg, ast.JoinedStr) or (isinstance(arg, ast.BinOp) and isinstance(arg.op, (ast.Mod, ast.Add)) and
                              any(isinstance(x, (ast.Name, ast.Call)) for x in ast.walk(arg))) or \
                              (isinstance(arg, ast.Call) and getattr(arg.func, "attr", "") == "format")
                    if dynamic and func.name not in allowed:
                        offenders.append(f"{fn}:{func.name}:{call.lineno}")
        self.assertEqual(offenders, [])

    def test_injection_strings_are_inert(self):
        self.add_medicine("Safe")
        c = self.client_for("manager")
        for payload in ("' OR 1=1 --", "'; DROP TABLE medicines; --", "%' UNION SELECT password_hash FROM users --"):
            self.assertEqual(c.get("/medicines", query_string={"q": payload}).status_code, 200)
            self.assertEqual(c.get("/reports/export/sales", query_string={"category": payload}).status_code, 302)
            self.assertEqual(c.get("/logs", query_string={"q": payload}).status_code, 403)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM medicines").fetchone()[0], 1)

    def test_v2_database_is_migrated_without_losing_data(self):
        path = os.path.join(self.tmp, "v2.db")
        raw = sqlite3.connect(path)
        raw.executescript(open(os.path.join(os.path.dirname(__file__), "fixtures", "schema_v2.sql"), encoding="utf-8").read())
        raw.execute("INSERT INTO users (username, full_name, password_hash, role) VALUES ('boss','Boss','x','admin')")
        raw.execute("INSERT INTO medicines (name, brand, strength, manufacturer) VALUES ('Napa','Square','500mg','Square Pharmaceuticals')")
        raw.execute("INSERT INTO sales (invoice_no, user_id, subtotal, discount, total) VALUES ('INV-1',1,1000,100,900)")
        raw.commit(); raw.close()
        conn = db.connect(path)
        db.init_schema(conn); db.init_schema(conn)  # idempotent
        self.assertEqual(conn.execute("SELECT username, role FROM users").fetchone()["role"], "admin")
        sale = conn.execute("SELECT total, discount_pct_bp, customer_id FROM sales").fetchone()
        self.assertEqual((sale["total"], sale["discount_pct_bp"], sale["customer_id"]), (900, 0, None))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM pharmaceutical_manufacturers").fetchone()[0], 20)
        med = conn.execute("SELECT m.manufacturer_id, p.name FROM medicines m JOIN pharmaceutical_manufacturers p ON p.id=m.manufacturer_id").fetchone()
        self.assertEqual(med["name"], "Square Pharmaceuticals PLC")  # existing free-text value linked, not discarded
        self.assertEqual(conn.execute("SELECT max_bp FROM discount_policies WHERE kind='role' AND subject='staff'").fetchone()[0], 800)
        conn.close()

    def test_audit_log_is_append_only(self):
        self.conn.execute("INSERT INTO activity_logs (user_id, action) VALUES (NULL, 'X')")
        with self.assertRaises(sqlite3.DatabaseError):
            self.conn.execute("UPDATE activity_logs SET action='Y'")
        with self.assertRaises(sqlite3.DatabaseError):
            self.conn.execute("DELETE FROM activity_logs")


class TestEncryption(AppTestCase):
    def test_encrypted_backup_roundtrip_and_tamper_detection(self):
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts"))
        import backup_db as bk
        self.add_medicine("Backup-Me")
        out = os.path.join(self.tmp, "bk")
        path, manifest = bk.create_backup(self.db_path, out, b"correct horse battery staple")
        self.assertTrue(path.endswith(".db.enc")); self.assertEqual(len(manifest["sha256_encrypted_file"]), 64)
        blob = open(path, "rb").read()
        self.assertNotIn(b"Backup-Me", blob); self.assertNotIn(b"SQLite format", blob)
        raw = bk.verify_backup(path, b"correct horse battery staple")
        self.assertTrue(raw.startswith(b"SQLite format 3"))
        with self.assertRaises(ValueError):
            bk.verify_backup(path, b"wrong passphrase!!")
        bad = bytearray(blob); bad[-5] ^= 1
        open(path, "wb").write(bytes(bad))
        with self.assertRaises(ValueError):
            bk.verify_backup(path, b"correct horse battery staple")

    @unittest.skipUnless(db.sqlcipher_available(), "sqlcipher3 not installed")
    def test_sqlcipher_encrypts_file_and_rejects_wrong_key(self):
        path = os.path.join(self.tmp, "enc.db")
        conn = db.connect(path, key="my-long-random-key")
        conn.execute("CREATE TABLE t (v TEXT)"); conn.execute("INSERT INTO t VALUES ('top-secret-patient')"); conn.close()
        self.assertNotIn(b"top-secret-patient", open(path, "rb").read())
        self.assertNotIn(b"SQLite format", open(path, "rb").read(32))
        with self.assertRaises(RuntimeError):
            db.connect(path, key="wrong-key")
        self.assertEqual(db.connect(path, key="my-long-random-key").execute("SELECT v FROM t").fetchone()[0], "top-secret-patient")

    def test_key_without_library_fails_closed_unless_fallback(self):
        orig, orig_env = db._sqlcipher, os.environ.get("DB_ALLOW_UNENCRYPTED")
        try:
            db._sqlcipher = None
            os.environ.pop("DB_ALLOW_UNENCRYPTED", None)
            with self.assertRaises(RuntimeError):
                db.connect(os.path.join(self.tmp, "x.db"), key="k")
            os.environ["DB_ALLOW_UNENCRYPTED"] = "1"
            db.connect(os.path.join(self.tmp, "x.db"), key="k").close()
        finally:
            db._sqlcipher = orig
            os.environ.pop("DB_ALLOW_UNENCRYPTED", None)
            if orig_env is not None:
                os.environ["DB_ALLOW_UNENCRYPTED"] = orig_env


if __name__ == "__main__":
    unittest.main()
