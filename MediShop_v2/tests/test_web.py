"""Web-layer tests: auth, RBAC, CSRF, CRUD, invoices, injection, XSS, errors, headers."""
import json
import unittest
from datetime import timedelta

from tests.helpers import PW, AppTestCase


class TestAuth(AppTestCase):
    def test_login_logout_and_session(self):
        c = self.client_for("manager")
        self.assertEqual(c.get("/dashboard").status_code, 200)
        self.assertEqual(self.post(c, "/logout").status_code, 302)
        self.assertEqual(c.get("/dashboard").status_code, 302)       # session gone

    def test_wrong_password_generic_message_and_lockout(self):
        c = self.app.test_client()
        for _ in range(5):
            r = self.post(c, "/login", {"username": "staff", "password": "wrong"})
            self.assertEqual(r.status_code, 401)
            self.assertIn(b"Invalid username or password", r.data)
        r = self.post(c, "/login", {"username": "staff", "password": PW})   # correct but now locked
        self.assertEqual(r.status_code, 401)
        self.assertIn(b"Too many failed attempts", r.data)

    def test_unknown_user_same_message(self):
        c = self.app.test_client()
        r = self.post(c, "/login", {"username": "nobody", "password": "x"})
        self.assertIn(b"Invalid username or password", r.data)

    def test_passwords_are_hashed(self):
        h = self.conn.execute("SELECT password_hash FROM users WHERE username='admin'").fetchone()[0]
        self.assertNotIn(PW, h)
        self.assertTrue(h.startswith(("scrypt:", "pbkdf2:")))

    def test_open_redirect_blocked(self):
        c = self.app.test_client()
        r = c.post("/login?next=//evil.com", data={"username": "staff", "password": PW, "csrf_token": self.token(c)})
        self.assertNotIn("evil.com", r.headers["Location"])

    def test_deactivated_user_loses_session(self):
        c = self.client_for("staff")
        self.conn.execute("UPDATE users SET is_active=0 WHERE username='staff'")
        self.assertEqual(c.get("/dashboard").status_code, 302)

    def test_session_cookie_flags_and_headers(self):
        r = self.app.test_client().get("/login")
        cookie = r.headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])
        self.assertEqual(r.headers["X-Frame-Options"], "DENY")
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        self.assertNotIn("Access-Control-Allow-Origin", r.headers)    # no CORS


class TestRBAC(AppTestCase):
    def test_unauthenticated_access_blocked(self):
        c = self.app.test_client()
        for url in ("/dashboard", "/medicines", "/suppliers", "/purchases", "/reports", "/users", "/sales/new"):
            self.assertEqual(c.get(url).status_code, 302, url)
        r = c.get("/api/medicines/search?q=a")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(self.post(c, "/api/sales", {}).status_code, 401)

    def test_staff_cannot_open_manager_or_admin_pages(self):
        c = self.client_for("staff")
        for url in ("/suppliers", "/purchases", "/purchases/new", "/reports", "/users", "/logs", "/medicines/new"):
            self.assertEqual(c.get(url).status_code, 403, url)
        self.assertEqual(self.post(c, "/medicines/new", {"name": "X"}).status_code, 403)
        self.assertEqual(c.get("/sales/new").status_code, 200)

    def test_manager_and_admin_boundaries(self):
        m = self.client_for("manager")
        self.assertEqual(m.get("/users").status_code, 403)
        self.assertEqual(m.get("/reports").status_code, 200)
        a = self.client_for("admin")
        self.assertEqual(a.get("/users").status_code, 200)
        self.assertEqual(a.get("/reports").status_code, 200)
        self.assertEqual(a.get("/purchases").status_code, 403)
        self.assertEqual(a.get("/medicines/new").status_code, 403)
        self.assertEqual(a.get("/sales/new").status_code, 403)

    def test_staff_sees_only_own_invoices(self):
        mid = self.add_medicine()
        self.add_batch(mid, "A", 50, 100)
        from app.services import create_sale
        sid, _ = create_sale(self.conn, self.users["manager"], [{"medicine_id": mid, "quantity": 1}])
        self.assertEqual(self.client_for("staff").get(f"/sales/{sid}").status_code, 404)
        self.assertEqual(self.client_for("manager").get(f"/sales/{sid}").status_code, 200)


class TestCSRF(AppTestCase):
    def test_post_without_token_rejected(self):
        c = self.client_for("manager")
        r = c.post("/categories", data={"name": "Evil"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0], 0)
        r = c.post("/logout", data={"csrf_token": "forged"})
        self.assertEqual(r.status_code, 400)


class TestCrud(AppTestCase):
    def test_medicine_crud(self):
        c = self.client_for("manager")
        self.post(c, "/categories", {"name": "Painkiller"})
        cid = self.conn.execute("SELECT id FROM categories").fetchone()[0]
        r = self.post(c, "/medicines/new", {"name": "Napa", "generic_name": "Paracetamol", "brand": "Beximco",
                                            "strength": "500mg", "category_id": cid, "min_stock": "5"})
        self.assertEqual(r.status_code, 302)
        mid = self.conn.execute("SELECT id FROM medicines WHERE name='Napa'").fetchone()[0]
        self.assertIn(b"Napa", c.get("/medicines?q=para").data)
        self.assertNotIn(b"Napa", c.get("/medicines?q=zzz").data)
        self.post(c, f"/medicines/{mid}/edit", {"name": "Napa Extra", "min_stock": "7", "brand": "Beximco", "strength": "500mg"})
        self.assertEqual(self.conn.execute("SELECT min_stock FROM medicines WHERE id=?", (mid,)).fetchone()[0], 7)
        # duplicate rejected
        r = self.post(c, "/medicines/new", {"name": "Napa Extra", "brand": "Beximco", "strength": "500mg", "min_stock": "1"})
        self.assertEqual(r.status_code, 400)
        # invalid number rejected
        r = self.post(c, "/medicines/new", {"name": "Bad", "min_stock": "-4"})
        self.assertEqual(r.status_code, 400)
        # delete without history -> real delete; with history -> archive
        self.post(c, f"/medicines/{mid}/delete")
        self.assertIsNone(self.conn.execute("SELECT id FROM medicines WHERE id=?", (mid,)).fetchone())
        m2 = self.add_medicine("Keep")
        self.add_batch(m2, "K", 3, 50)
        self.post(c, f"/medicines/{m2}/delete")
        self.assertEqual(self.conn.execute("SELECT is_active FROM medicines WHERE id=?", (m2,)).fetchone()[0], 0)

    def test_supplier_crud_and_history(self):
        c = self.client_for("manager")
        self.assertEqual(self.post(c, "/suppliers/new", {"name": "Acme", "phone": "017", "email": "bad email"}).status_code, 400)
        self.assertEqual(self.post(c, "/suppliers/new", {"name": "Acme", "phone": "017", "email": "a@b.com"}).status_code, 302)
        sid = self.conn.execute("SELECT id FROM suppliers").fetchone()[0]
        self.post(c, f"/suppliers/{sid}/edit", {"name": "Acme Ltd"})
        self.assertIn(b"Acme Ltd", c.get("/suppliers").data)
        mid = self.add_medicine()
        exp = (self.today + timedelta(days=200)).isoformat()
        r = self.post(c, "/purchases/new", {"supplier_id": sid, "medicine_id[]": [mid], "batch_no[]": ["PB1"],
                                            "expiry_date[]": [exp], "quantity[]": ["12"], "unit_cost[]": ["3"], "selling_price[]": ["5"]})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.conn.execute("SELECT quantity FROM batches WHERE batch_no='PB1'").fetchone()[0], 12)
        self.assertEqual(c.get(f"/suppliers/{sid}").status_code, 200)
        self.post(c, f"/suppliers/{sid}/delete")      # has purchases -> archived
        self.assertEqual(self.conn.execute("SELECT is_active FROM suppliers WHERE id=?", (sid,)).fetchone()[0], 0)

    def test_user_management(self):
        a = self.client_for("admin")
        r = self.post(a, "/users/new", {"username": "newbie", "full_name": "New B", "role": "staff", "password": "weak"})
        self.assertEqual(r.status_code, 400)
        r = self.post(a, "/users/new", {"username": "newbie", "full_name": "New B", "role": "staff", "password": "Goodpass1!x"})
        self.assertEqual(r.status_code, 302)
        r = self.post(a, "/users/new", {"username": "newbie", "full_name": "Dup", "role": "staff", "password": "Goodpass1!x"})
        self.assertEqual(r.status_code, 400)
        self.post(a, f"/users/{self.users['admin']}/toggle")        # cannot deactivate self
        self.assertEqual(self.conn.execute("SELECT is_active FROM users WHERE username='admin'").fetchone()[0], 1)


class TestSalesApi(AppTestCase):
    def setUp(self):
        super().setUp()
        self.mid = self.add_medicine("Napa")
        self.a = self.add_batch(self.mid, "A", 10, 30)
        self.b = self.add_batch(self.mid, "B", 20, 200)

    def api_sale(self, client, payload):
        with client.session_transaction() as s:
            tok = s["csrf"]
        return client.post("/api/sales", data=json.dumps(payload), content_type="application/json", headers={"X-CSRF-Token": tok})

    def test_sale_flow_and_printable_invoice(self):
        c = self.client_for("staff")
        r = self.api_sale(c, {"items": [{"medicine_id": self.mid, "quantity": 15}], "discount": "10.00", "customer_name": "Rahim"})
        self.assertEqual(r.status_code, 201)
        body = r.get_json()
        inv = c.get(body["invoice_url"])
        self.assertEqual(inv.status_code, 200)
        self.assertIn(body["invoice_no"].encode(), inv.data)
        self.assertIn(b"Print invoice", inv.data)
        self.assertEqual((self.stock(self.a), self.stock(self.b)), (0, 15))

    def test_api_rejections(self):
        c = self.client_for("staff")
        r = self.api_sale(c, {"items": [{"medicine_id": self.mid, "quantity": 500}]})
        self.assertEqual(r.status_code, 422)
        self.assertIn("Not enough", r.get_json()["error"])
        self.assertEqual(self.api_sale(c, {"items": [{"medicine_id": self.mid, "quantity": -1}]}).status_code, 422)
        self.assertEqual(self.api_sale(c, {"items": "oops"}).status_code, 422)
        self.assertEqual(c.post("/api/sales", data="not json", content_type="application/json",
                                headers={"X-CSRF-Token": "bad"}).status_code, 400)

    def test_search_sql_injection_safe(self):
        c = self.client_for("staff")
        for q in ("' OR 1=1 --", "%", "_", "'; DROP TABLE medicines; --"):
            r = c.get("/api/medicines/search", query_string={"q": q})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.get_json()["results"], [])
        self.assertEqual(len(c.get("/api/medicines/search?q=nap").get_json()["results"]), 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM medicines").fetchone()[0], 1)

    def test_login_sql_injection_fails(self):
        c = self.app.test_client()
        r = self.post(c, "/login", {"username": "admin' --", "password": "x"})
        self.assertEqual(r.status_code, 401)
        r = self.post(c, "/login", {"username": "' OR '1'='1", "password": "' OR '1'='1"})
        self.assertEqual(r.status_code, 401)


class TestXssAndErrors(AppTestCase):
    def test_xss_is_escaped(self):
        c = self.client_for("manager")
        payload = "<script>alert(1)</script>"
        self.post(c, "/medicines/new", {"name": payload, "min_stock": "1"})
        html = c.get("/medicines").data.decode()
        self.assertNotIn(payload, html)
        self.assertIn("&lt;script&gt;", html)
        self.post(c, "/categories", {"name": '"><img src=x onerror=alert(1)>'})
        self.assertNotIn("<img src=x", c.get("/categories").data.decode())

    def test_error_pages_do_not_leak(self):
        c = self.client_for("manager")
        r = c.get("/medicines/99999")
        self.assertEqual(r.status_code, 404)
        self.assertNotIn(b"Traceback", r.data)
        self.assertEqual(c.get("/api/nothing").get_json()["ok"], False)
        self.assertEqual(c.post("/dashboard").status_code, 400)       # CSRF first
        self.assertEqual(self.post(c, "/dashboard").status_code, 405)

    def test_report_input_validation_and_pages(self):
        c = self.client_for("manager")
        for kind in ("sales", "purchases", "inventory", "expiry", "lowstock"):
            self.assertEqual(c.get(f"/reports?type={kind}").status_code, 200)
        self.assertIn(b"valid date", c.get("/reports?start=garbage").data)
        self.assertIn(b"Unknown report", c.get("/reports?type=hack").data)
        for period in ("daily", "weekly", "monthly"):
            self.assertEqual(c.get(f"/reports?type=sales&period={period}").status_code, 200)

    def test_responsive_markup_present(self):
        html = self.client_for("manager").get("/dashboard").data.decode()
        self.assertIn('name="viewport"', html)
        css = open("app/static/css/style.css", encoding="utf-8").read()
        self.assertIn("@media (max-width:760px)", css)


class TestRepoHygiene(unittest.TestCase):
    def test_forbidden_name_absent(self):
        import os
        needle = ("fa" + "him").lower()
        for root, dirs, files in os.walk("."):
            dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "instance")]
            for f in files:
                if f.endswith((".pyc", ".db", ".zip")):
                    continue
                path = os.path.join(root, f)
                with open(path, encoding="utf-8", errors="ignore") as fh:
                    self.assertNotIn(needle, fh.read().lower(), path)

    def test_no_real_env_file(self):
        import os
        self.assertFalse(os.path.exists(".env"))


if __name__ == "__main__":
    unittest.main()
