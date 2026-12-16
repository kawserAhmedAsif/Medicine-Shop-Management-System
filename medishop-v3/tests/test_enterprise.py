"""RBAC, discount engine + approvals, family verification, customer portal isolation, manufacturers, notifications."""
import io
import json

from app.auth import hash_password
from app.services import create_sale
from tests.helpers import PW, AppTestCase

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x9a\xa0\xa0\x00\x00\x00\x00IEND\xaeB`\x82")


class Base(AppTestCase):
    def setUp(self):
        super().setUp()
        self.mid = self.add_medicine("Napa")
        self.bid = self.add_batch(self.mid, "B1", 500, 400, price=1000, cost=600)

    def api(self, client, url, payload):
        with client.session_transaction() as s:
            tok = s["csrf"]
        return client.post(url, data=json.dumps(payload), content_type="application/json", headers={"X-CSRF-Token": tok})

    def sell(self, role, pct=None, qty=10, customer_id=None, approval_id=None, client=None, **extra):
        body = {"items": [{"medicine_id": self.mid, "quantity": qty}], "customer_id": customer_id, "approval_id": approval_id}
        if pct is not None:
            body["discount_pct"] = str(pct)
        body.update(extra)
        return self.api(client or self.client_for(role), "/api/sales", body)

    def sale_row(self, sale_no=None):
        return self.conn.execute("SELECT * FROM sales ORDER BY id DESC LIMIT 1").fetchone()

    def make_customer(self, name="Rahim Uddin", mobile="01711000001", category="general"):
        cid = self.conn.execute("INSERT INTO customers (full_name, mobile, category) VALUES (?,?,?)", (name, mobile, category)).lastrowid
        self.conn.execute("UPDATE customers SET customer_code=? WHERE id=?", (f"CUS-{cid:06d}", cid))
        return cid

    def make_user(self, username, role):
        return self.conn.execute("INSERT INTO users (username, full_name, password_hash, role) VALUES (?,?,?,?)",
                                 (username, username.title(), hash_password(PW), role)).lastrowid

    def login(self, username):
        c = self.app.test_client()
        r = c.post("/login", data={"username": username, "password": PW, "csrf_token": self.token(c)})
        self.assertEqual(r.status_code, 302)
        return c


class TestDiscountLimits(Base):
    def test_staff_within_authority_is_calculated_by_server(self):
        r = self.sell("staff", pct=5)
        self.assertEqual(r.status_code, 201, r.get_json())
        s = self.sale_row()
        self.assertEqual((s["subtotal"], s["discount"], s["total"], s["discount_pct_bp"], s["discount_category"]), (10000, 500, 9500, 500, "manual"))
        t = self.conn.execute("SELECT * FROM discount_transactions WHERE sale_id=?", (s["id"],)).fetchone()
        self.assertEqual((t["role"], t["requested_bp"], t["applied_bp"], t["max_allowed_bp"], t["discount_amount"], t["user_id"]),
                         ("staff", 500, 500, 800, 500, self.users["staff"]))

    def test_above_authority_is_rejected_and_nothing_is_sold(self):
        r = self.sell("staff", pct=9)
        self.assertEqual(r.status_code, 422)
        self.assertTrue(r.get_json()["needs_approval"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0], 0)
        self.assertEqual(self.stock(self.bid), 500)

    def test_browser_cannot_submit_an_amount_or_allowance(self):
        r = self.sell("staff", discount="50.00")
        self.assertEqual(r.status_code, 422)
        self.assertIn("percentage", r.get_json()["error"])
        r = self.sell("staff", pct=5, max_bp=9999, authority=100, user_role="admin")  # unknown fields are ignored
        self.assertEqual(r.status_code, 201)
        self.assertEqual(self.sale_row()["discount_pct_bp"], 500)

    def test_junk_percentages(self):
        for bad in ("-1", "101", "abc", "5.555", "nan", "inf"):
            self.assertEqual(self.sell("staff", pct=bad).status_code, 422, bad)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0], 0)

    def test_system_wide_maximum_cannot_be_bypassed_even_by_super_admin(self):
        self.assertEqual(self.sell("super_admin", pct=21).status_code, 422)
        self.assertEqual(self.sell("super_admin", pct=20).status_code, 201)

    def test_role_limits_differ(self):
        self.assertEqual(self.sell("manager", pct=12).status_code, 201)
        self.assertEqual(self.sell("manager", pct=12.5).status_code, 422)

    def test_preview_matches_final_sale(self):
        c = self.client_for("staff")
        pv = self.api(c, "/api/discount/preview", {"items": [{"medicine_id": self.mid, "quantity": 7}], "discount_pct": "6"}).get_json()
        self.assertEqual((pv["subtotal"], pv["total"], pv["authority_bp"], pv["remaining_bp"]), (7000, 420, 800, 200))
        self.sell("staff", pct=6, qty=7, client=c)
        self.assertEqual(self.sale_row()["discount"], 420)

    def test_rounding_is_half_up_in_paisa(self):
        self.conn.execute("UPDATE batches SET selling_price=1001")
        self.sell("staff", pct=5, qty=1)  # 1001 * 5% = 50.05 -> 50
        self.assertEqual(self.sale_row()["discount"], 50)
        self.sell("staff", pct=5, qty=3)  # 3003 * 5% = 150.15 -> 150
        self.assertEqual(self.sale_row()["discount"], 150)
        self.conn.execute("UPDATE batches SET selling_price=1010")
        self.sell("staff", pct=5, qty=1)  # 50.5 -> 51 (half up)
        self.assertEqual(self.sale_row()["discount"], 51)


class TestPoliciesAndRestrictions(Base):
    def test_only_super_admin_edits_policy_and_it_is_audited(self):
        pid = self.conn.execute("SELECT id FROM discount_policies WHERE subject='staff'").fetchone()[0]
        body = {"default_pct": "0", "max_pct": "3", "is_active": "1"}
        for role in ("admin", "manager", "staff"):
            self.assertEqual(self.post(self.client_for(role), f"/discounts/policy/{pid}", body).status_code, 403, role)
        r = self.post(self.client_for("super_admin"), f"/discounts/policy/{pid}", body)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.conn.execute("SELECT max_bp FROM discount_policies WHERE id=?", (pid,)).fetchone()[0], 300)
        log = self.conn.execute("SELECT details FROM activity_logs WHERE action='DISCOUNT_POLICY_CHANGED'").fetchone()
        self.assertIn("max 8%->3%", log["details"])
        self.assertEqual(self.sell("staff", pct=4).status_code, 422)   # the new limit applies immediately
        self.assertEqual(self.sell("staff", pct=3).status_code, 201)

    def test_policy_cannot_exceed_global_max_and_validates_input(self):
        c, pid = self.client_for("super_admin"), self.conn.execute("SELECT id FROM discount_policies WHERE subject='staff'").fetchone()[0]
        self.post(c, f"/discounts/policy/{pid}", {"default_pct": "0", "max_pct": "30", "is_active": "1"})
        self.assertEqual(self.conn.execute("SELECT max_bp FROM discount_policies WHERE id=?", (pid,)).fetchone()[0], 800)
        self.post(c, f"/discounts/policy/{pid}", {"default_pct": "9", "max_pct": "5", "is_active": "1"})  # default > max
        self.assertEqual(self.conn.execute("SELECT max_bp FROM discount_policies WHERE id=?", (pid,)).fetchone()[0], 800)

    def test_lowering_global_max_caps_everything(self):
        self.post(self.client_for("super_admin"), "/discounts/global", {"global_max": "6"})
        self.assertEqual(self.sell("manager", pct=7).status_code, 422)
        self.assertEqual(self.sell("manager", pct=6).status_code, 201)

    def test_category_restriction_blocks_discount(self):
        cat = self.conn.execute("INSERT INTO categories (name) VALUES ('Controlled')").lastrowid
        self.conn.execute("UPDATE medicines SET category_id=?", (cat,))
        self.post(self.client_for("super_admin"), "/discounts/restriction", {"scope_type": "category", "scope_id": str(cat), "max_pct": "0"})
        self.assertEqual(self.sell("staff", pct=5).status_code, 201)
        self.assertEqual(self.sale_row()["discount"], 0)

    def test_medicine_restriction_caps_discount(self):
        self.post(self.client_for("super_admin"), "/discounts/restriction", {"scope_type": "medicine", "scope_id": str(self.mid), "max_pct": "2"})
        self.sell("staff", pct=5)
        self.assertEqual(self.sale_row()["discount"], 200)

    def test_promotion_applies_only_inside_its_dates(self):
        c = self.client_for("super_admin")
        self.post(c, "/discounts/promo", {"name": "Winter", "pct": "4", "valid_from": "2000-01-01", "valid_to": "2000-12-31"})
        self.sell("staff")
        self.assertEqual(self.sale_row()["discount"], 0)
        self.post(c, "/discounts/promo", {"name": "Now", "pct": "4"})
        self.sell("staff")
        s = self.sale_row()
        self.assertEqual((s["discount"], s["discount_category"]), (400, "promo"))

    def test_permission_matrix_is_enforced_on_server(self):
        form = {f"{r}:{p}": "1" for r, p in [("manager", "make_sales"), ("manager", "manage_inventory")]}
        self.assertEqual(self.post(self.client_for("admin"), "/roles", form).status_code, 403)  # only super admin edits permissions
        self.post(self.client_for("super_admin"), "/roles", form)  # staff loses make_sales
        self.assertEqual(self.sell("staff", pct=1).status_code, 403)
        self.assertEqual(self.sell("manager", pct=1).status_code, 201)
        self.assertTrue(self.conn.execute("SELECT 1 FROM activity_logs WHERE action='PERMISSION_CHANGED'").fetchone())


class TestApprovals(Base):
    def request_approval(self, role, pct, qty=10):
        r = self.api(self.client_for(role), "/api/discount/request", {"items": [{"medicine_id": self.mid, "quantity": qty}], "discount_pct": str(pct), "reason": "regular customer"})
        return r

    def test_full_exception_flow(self):
        staff = self.client_for("staff")
        r = self.api(staff, "/api/discount/request", {"items": [{"medicine_id": self.mid, "quantity": 10}], "discount_pct": "10"})
        self.assertEqual(r.status_code, 200, r.get_json())
        aid = r.get_json()["approval_id"]
        self.assertTrue(self.conn.execute("SELECT 1 FROM notifications WHERE user_id=? AND kind='discount'", (self.users["manager"],)).fetchone())
        self.assertEqual(self.sell("staff", pct=10, approval_id=aid, client=staff).status_code, 422)   # not approved yet
        mgr = self.client_for("manager")
        self.assertEqual(self.post(mgr, f"/discounts/approvals/{aid}/decide", {"decision": "approve"}).status_code, 302)
        self.assertEqual(self.conn.execute("SELECT status FROM discount_approvals WHERE id=?", (aid,)).fetchone()[0], "approved")
        # a different cart / different percentage cannot ride on this approval
        self.assertEqual(self.sell("staff", pct=10, qty=11, approval_id=aid, client=staff).status_code, 422)
        self.assertEqual(self.sell("staff", pct=11, approval_id=aid, client=staff).status_code, 422)
        ok = self.sell("staff", pct=10, approval_id=aid, client=staff)
        self.assertEqual(ok.status_code, 201, ok.get_json())
        s = self.sale_row()
        self.assertEqual((s["discount"], s["discount_category"]), (1000, "approved_exception"))
        self.assertEqual(self.conn.execute("SELECT status, used_sale_id FROM discount_approvals WHERE id=?", (aid,)).fetchone()[:], ("used", s["id"]))
        self.assertEqual(self.sell("staff", pct=10, approval_id=aid, client=staff).status_code, 422)   # single use
        actions = {r[0] for r in self.conn.execute("SELECT action FROM activity_logs")}
        self.assertTrue({"DISCOUNT_APPROVAL_REQUESTED", "DISCOUNT_APPROVAL_APPROVED", "SALE_CREATED"} <= actions)

    def test_approval_belongs_to_the_requester(self):
        aid = self.request_approval("staff", 10).get_json()["approval_id"]
        self.post(self.client_for("manager"), f"/discounts/approvals/{aid}/decide", {"decision": "approve"})
        # someone else's approval id invalidates the sale outright (strict), and leaves the approval untouched
        self.assertEqual(self.sell("manager", pct=10, approval_id=aid).status_code, 422)
        self.assertEqual(self.sell("manager", pct=10).status_code, 201)  # within the manager's own 12%
        self.assertEqual(self.conn.execute("SELECT status FROM discount_approvals WHERE id=?", (aid,)).fetchone()[0], "approved")
        other = self.make_user("staff2", "staff")
        self.assertEqual(self.sell("staff", pct=10, approval_id=aid, client=self.login("staff2")).status_code, 422)

    def test_approver_needs_rank_and_authority(self):
        aid = self.request_approval("staff", 15).get_json()["approval_id"]          # above manager's 12% authority
        self.post(self.client_for("manager"), f"/discounts/approvals/{aid}/decide", {"decision": "approve"})
        self.assertEqual(self.conn.execute("SELECT status FROM discount_approvals WHERE id=?", (aid,)).fetchone()[0], "pending")
        self.post(self.client_for("admin"), f"/discounts/approvals/{aid}/decide", {"decision": "approve"})
        self.assertEqual(self.conn.execute("SELECT status FROM discount_approvals WHERE id=?", (aid,)).fetchone()[0], "approved")

    def test_manager_request_needs_a_higher_role_and_nobody_can_self_approve(self):
        aid = self.request_approval("manager", 14).get_json()["approval_id"]
        self.post(self.client_for("manager"), f"/discounts/approvals/{aid}/decide", {"decision": "approve"})
        self.assertEqual(self.conn.execute("SELECT status FROM discount_approvals WHERE id=?", (aid,)).fetchone()[0], "pending")
        self.assertTrue(self.conn.execute("SELECT 1 FROM notifications WHERE user_id=?", (self.users["admin"],)).fetchone())

    def test_cannot_request_beyond_global_max_or_within_authority(self):
        self.assertEqual(self.request_approval("staff", 25).status_code, 400)
        self.assertEqual(self.request_approval("staff", 5).status_code, 400)

    def test_rejected_request_cannot_be_used(self):
        aid = self.request_approval("staff", 10).get_json()["approval_id"]
        self.post(self.client_for("manager"), f"/discounts/approvals/{aid}/decide", {"decision": "reject", "note": "no"})
        self.assertEqual(self.sell("staff", pct=10, approval_id=aid).status_code, 422)

    def test_staff_cannot_open_approval_pages_or_see_others_requests(self):
        aid = self.request_approval("staff", 10).get_json()["approval_id"]
        staff = self.client_for("staff")
        self.assertEqual(staff.get("/discounts/approvals").status_code, 403)
        self.assertEqual(self.post(staff, f"/discounts/approvals/{aid}/decide", {"decision": "approve"}).status_code, 403)
        self.make_user("staff2", "staff")
        self.assertEqual(self.login("staff2").get(f"/api/discount/approval/{aid}").status_code, 404)


class TestCustomersAndFamily(Base):
    def test_general_customer_gets_standard_discount_automatically(self):
        cid = self.make_customer()
        self.assertEqual(self.sell("staff", customer_id=cid).status_code, 201)
        s = self.sale_row()
        self.assertEqual((s["discount"], s["discount_category"], s["customer_id"], s["customer_name"]), (300, "customer", cid, "Rahim Uddin"))

    def test_customer_entitlement_stacks_by_max_not_sum(self):
        cid = self.make_customer()
        self.sell("staff", customer_id=cid, pct=5)
        self.assertEqual(self.sale_row()["discount"], 500)
        self.sell("staff", customer_id=cid, pct=1)
        self.assertEqual(self.sale_row()["discount"], 300)

    def test_inactive_customer_is_refused(self):
        cid = self.make_customer()
        self.conn.execute("UPDATE customers SET status='inactive' WHERE id=?", (cid,))
        self.assertEqual(self.sell("staff", customer_id=cid).status_code, 422)

    def test_family_workflow_end_to_end(self):
        staff_c, mgr, adm, sup = self.client_for("staff"), self.client_for("manager"), self.client_for("admin"), self.client_for("super_admin")
        # no employee profile yet -> cannot register
        self.post(staff_c, "/family", {"full_name": "Mina", "relationship": "spouse", "mobile": "01711000002"})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM employee_family_members").fetchone()[0], 0)
        self.assertEqual(self.post(adm, f"/employees/{self.users['staff']}/profile", {"designation": "Cashier"}).status_code, 302)
        self.assertEqual(self.conn.execute("SELECT employee_code FROM employee_profiles").fetchone()[0], "EMP-0001")
        self.post(staff_c, "/family", {"full_name": "Mina", "relationship": "spouse", "mobile": "01711000002"})
        fid = self.conn.execute("SELECT id FROM employee_family_members").fetchone()[0]
        # pending member has no customer record -> cannot be selected, and no discount is possible
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0], 0)
        # manager may request verification but not approve; staff may not do either
        self.assertEqual(self.post(mgr, f"/family/{fid}/request").status_code, 302)
        self.assertEqual(self.post(mgr, f"/family/{fid}/decide", {"decision": "approve"}).status_code, 403)
        self.assertEqual(self.post(staff_c, f"/family/{fid}/decide", {"decision": "approve"}).status_code, 403)
        self.assertEqual(self.post(staff_c, f"/family/{fid}/request").status_code, 403)
        self.assertEqual(self.post(adm, f"/family/{fid}/decide", {"decision": "approve"}).status_code, 302)
        row = self.conn.execute("SELECT * FROM employee_family_members WHERE id=?", (fid,)).fetchone()
        self.assertEqual((row["status"], row["membership_id"]), ("verified", f"FAM-{fid:06d}"))
        cust = self.conn.execute("SELECT * FROM customers WHERE id=?", (row["customer_id"],)).fetchone()
        self.assertEqual(cust["category"], "family")
        # the verified family member is found at POS and gets the family discount automatically, even above staff's own 8%
        res = staff_c.get("/api/customers/search?q=FAM-").get_json()["results"]
        self.assertEqual((res[0]["membership_id"], res[0]["entitlement_pct"], res[0]["relationship"]), (f"FAM-{fid:06d}", 10.0, "spouse"))
        self.assertEqual(self.sell("staff", customer_id=cust["id"], client=staff_c).status_code, 201)
        s = self.sale_row()
        self.assertEqual((s["discount"], s["discount_category"], s["discount_pct_bp"]), (1000, "family", 1000))
        inv = staff_c.get(f"/invoices/{s['id']}" if False else f"/sales/{s['id']}").data
        self.assertIn(b"Employee family discount", inv)
        self.assertIn(f"FAM-{fid:06d}".encode(), inv)
        # revoke -> discount stops immediately
        self.post(adm, f"/family/{fid}/decide", {"decision": "revoke"})
        self.assertEqual(self.sell("staff", customer_id=cust["id"], client=staff_c).status_code, 422)  # revoked => inactive customer

    def test_family_discount_requires_verified_record(self):
        cid = self.make_customer(category="family")  # a 'family' customer WITHOUT a verified family record
        self.assertEqual(self.sell("staff", customer_id=cid).status_code, 201)
        self.assertEqual(self.sale_row()["discount"], 0)

    def test_employee_cannot_approve_own_family(self):
        self.post(self.client_for("admin"), f"/employees/{self.users['admin']}/profile", {"designation": "Admin"})
        adm = self.client_for("admin")
        self.post(adm, "/family", {"full_name": "Karim", "relationship": "child", "mobile": "01711000003"})
        fid = self.conn.execute("SELECT id FROM employee_family_members").fetchone()[0]
        self.post(adm, f"/family/{fid}/decide", {"decision": "approve"})
        self.assertEqual(self.conn.execute("SELECT status FROM employee_family_members WHERE id=?", (fid,)).fetchone()[0], "pending")
        self.post(self.client_for("super_admin"), f"/family/{fid}/decide", {"decision": "approve"})
        self.assertEqual(self.conn.execute("SELECT status FROM employee_family_members WHERE id=?", (fid,)).fetchone()[0], "verified")

    def test_crm_register_search_duplicate_and_history(self):
        c = self.client_for("staff")
        r = self.post(c, "/customers/new", {"full_name": "Salma", "mobile": "01711555555", "email": "s@example.com"})
        self.assertEqual(r.status_code, 302)
        cust = self.conn.execute("SELECT * FROM customers").fetchone()
        self.assertEqual((cust["customer_code"], cust["category"]), (f"CUS-{cust['id']:06d}", "general"))
        self.assertEqual(self.post(c, "/customers/new", {"full_name": "Dup", "mobile": "01711555555"}).status_code, 400)
        self.assertEqual(self.post(c, "/customers/new", {"full_name": "Bad", "mobile": "12ab"}).status_code, 400)
        self.sell("staff", customer_id=cust["id"], client=c)
        page = c.get(f"/customers/{cust['id']}").data
        self.assertIn(b"Purchase history", page)
        self.assertIn(b"Salma", c.get("/customers?q=0171155").data)
        self.assertEqual(c.get("/customers?q=%25%27%3B--").status_code, 200)

    def test_register_cannot_choose_family_category(self):
        self.post(self.client_for("staff"), "/customers/new", {"full_name": "Sneaky", "mobile": "01711999999", "category": "family"})
        self.assertEqual(self.conn.execute("SELECT category FROM customers").fetchone()[0], "general")


class TestCustomerPortal(Base):
    def setUp(self):
        super().setUp()
        self.c1, self.c2 = self.make_customer("Cust One", "01711000011"), self.make_customer("Cust Two", "01711000012")
        uid = self.make_user("cust1", "customer")
        self.conn.execute("UPDATE customers SET user_id=? WHERE id=?", (uid, self.c1))
        self.s1, _ = create_sale(self.conn, self.users["staff"], [{"medicine_id": self.mid, "quantity": 2}], seller_role="staff", customer_id=self.c1)
        self.s2, _ = create_sale(self.conn, self.users["staff"], [{"medicine_id": self.mid, "quantity": 2}], seller_role="staff", customer_id=self.c2)

    def invoice_no(self, sid):
        return self.conn.execute("SELECT invoice_no FROM sales WHERE id=?", (sid,)).fetchone()[0]

    def test_customer_sees_only_own_data(self):
        c = self.login("cust1")
        self.assertEqual(c.get("/me").status_code, 200)
        self.assertIn(b"CUS-%06d" % self.c1, c.get("/me").data)
        self.assertEqual(c.get(f"/sales/{self.s1}").status_code, 200)
        self.assertEqual(c.get(f"/sales/{self.s2}").status_code, 404)
        self.assertNotIn(b"INV-", c.get("/me/purchases").data.replace(self.invoice_no(self.s1).encode(), b""))
        html = c.get(f"/sales/{self.s1}").data
        self.assertNotIn(b"unit_cost", html)

    def test_customer_is_locked_out_of_staff_areas(self):
        c = self.login("cust1")
        for url in ("/dashboard", "/sales", "/medicines", "/customers", "/users", "/logs", "/reports", "/purchases", "/suppliers",
                    "/discounts", "/manufacturers", "/api/medicines/search?q=a", "/api/customers/search?q=cu", "/sales/new", "/roles",
                    "/reports/export/sales", "/inventory/history", "/family"):
            self.assertEqual(c.get(url).status_code, 403, url)
        self.assertEqual(self.sell("staff", client=c).status_code, 403)
        self.assertEqual(c.get("/").status_code, 302)

    def test_login_lands_on_portal_and_inactive_customer_cannot_sign_in(self):
        c = self.app.test_client()
        r = c.post("/login", data={"username": "cust1", "password": PW, "csrf_token": self.token(c)})
        self.assertTrue(r.headers["Location"].endswith("/me"))
        self.post(self.client_for("staff"), f"/customers/{self.c1}/toggle")
        c2 = self.app.test_client()
        r = c2.post("/login", data={"username": "cust1", "password": PW, "csrf_token": self.token(c2)})
        self.assertEqual(r.status_code, 401)  # deactivated customer cannot sign in

    def test_admin_creates_customer_login_with_policy_enforced(self):
        adm = self.client_for("admin")
        self.post(adm, f"/customers/{self.c2}/account", {"username": "cust2", "password": "weak"})
        self.assertIsNone(self.conn.execute("SELECT user_id FROM customers WHERE id=?", (self.c2,)).fetchone()[0])
        self.post(adm, f"/customers/{self.c2}/account", {"username": "cust2", "password": "Str0ng-Passw0rd!"})
        self.assertIsNotNone(self.conn.execute("SELECT user_id FROM customers WHERE id=?", (self.c2,)).fetchone()[0])
        self.assertEqual(self.post(self.client_for("staff"), f"/customers/{self.c1}/account", {"username": "x", "password": "Str0ng-Passw0rd!"}).status_code, 403)


class TestUserHierarchy(Base):
    def user_form(self, role, name):
        return {"username": name, "full_name": name.title(), "role": role, "password": "Str0ng-Passw0rd!"}

    def test_admin_cannot_create_admin_or_super_admin(self):
        adm = self.client_for("admin")
        for role in ("super_admin", "admin"):
            self.post(adm, "/users/new", self.user_form(role, "x" + role))
        self.assertIsNone(self.conn.execute("SELECT 1 FROM users WHERE username LIKE 'xsuper%' OR username LIKE 'xadmin%'").fetchone())
        self.post(adm, "/users/new", self.user_form("manager", "newmgr"))
        self.assertEqual(self.conn.execute("SELECT role FROM users WHERE username='newmgr'").fetchone()[0], "manager")

    def test_super_admin_can_create_admin(self):
        self.post(self.client_for("super_admin"), "/users/new", self.user_form("admin", "admin2"))
        self.assertEqual(self.conn.execute("SELECT role FROM users WHERE username='admin2'").fetchone()[0], "admin")

    def test_admin_cannot_touch_super_admin_account(self):
        adm, sid = self.client_for("admin"), self.users["super_admin"]
        for path, data in ((f"/users/{sid}/reset", {"password": "Str0ng-Passw0rd!"}), (f"/users/{sid}/role", {"role": "staff"}), (f"/users/{sid}/toggle", {})):
            self.assertEqual(self.post(adm, path, data).status_code, 403, path)
        self.assertEqual(self.conn.execute("SELECT role FROM users WHERE id=?", (sid,)).fetchone()[0], "super_admin")

    def test_manager_cannot_promote_staff_and_cannot_manage_users(self):
        self.assertEqual(self.post(self.client_for("manager"), f"/users/{self.users['staff']}/role", {"role": "admin"}).status_code, 403)


class TestManufacturers(Base):
    def test_twenty_companies_seeded(self):
        names = [r[0] for r in self.conn.execute("SELECT name FROM pharmaceutical_manufacturers")]
        self.assertEqual(len(names), 20)
        for n in ("Square Pharmaceuticals PLC", "Eskayef Pharmaceuticals Ltd. (SK+F)", "Advanced Chemical Industries PLC (ACI)", "General Pharmaceuticals Ltd."):
            self.assertIn(n, names)
        page = self.client_for("staff").get("/manufacturers").data
        self.assertIn(b"Square Pharmaceuticals PLC", page)

    def test_suppliers_are_separate_objects(self):
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM suppliers").fetchone()[0], 0)

    def add(self, client, logo=None, name="Test Pharma Ltd.", filename="logo.png"):
        data = {"name": name, "website": "https://example.com", "csrf_token": self.token(client)}
        if logo is not None:
            data["logo"] = (io.BytesIO(logo), filename)
        return client.post("/manufacturers/new", data=data, content_type="multipart/form-data")

    def test_manager_adds_manufacturer_with_valid_logo_and_it_is_served_safely(self):
        c = self.client_for("manager")
        self.assertEqual(self.add(c, PNG).status_code, 302)
        row = self.conn.execute("SELECT * FROM pharmaceutical_manufacturers WHERE name='Test Pharma Ltd.'").fetchone()
        self.assertRegex(row["logo_file"], r"^[0-9a-f]{32}\.png$")  # random name, never the user's file name
        r = c.get(f"/manufacturers/{row['id']}/logo")
        self.assertEqual((r.status_code, r.mimetype), (200, "image/png"))
        self.assertEqual(self.app.test_client().get(f"/manufacturers/{row['id']}/logo").status_code, 302)  # login required

    def test_bad_uploads_are_rejected(self):
        c = self.client_for("manager")
        for blob, fn in ((b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>", "x.svg"),
                         (b"<?php echo 1; ?>", "shell.png"), (b"GIF89a" + b"0" * 20, "a.gif"), (PNG + b"0" * 600_000, "big.png")):
            r = self.add(c, blob, name="Bad " + fn, filename=fn)
            self.assertIn(r.status_code, (400, 413), fn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM pharmaceutical_manufacturers WHERE name LIKE 'Bad %'").fetchone()[0], 0)

    def test_permissions_and_validation(self):
        self.assertEqual(self.add(self.client_for("staff")).status_code, 403)
        c = self.client_for("manager")
        self.assertEqual(self.add(c, name="Square Pharmaceuticals PLC").status_code, 400)  # duplicate (case-insensitive unique)
        self.assertEqual(self.add(c, name="square pharmaceuticals plc").status_code, 400)
        r = c.post("/manufacturers/new", data={"name": "X Ltd", "website": "javascript:alert(1)", "csrf_token": self.token(c)})
        self.assertEqual(r.status_code, 400)

    def test_medicine_links_to_manufacturer_and_new_fields_work(self):
        c = self.client_for("manager")
        mf = self.conn.execute("SELECT id FROM pharmaceutical_manufacturers WHERE name LIKE 'Renata%'").fetchone()[0]
        form = {"name": "Seclo", "generic_name": "Omeprazole", "brand": "Square", "strength": "20mg", "manufacturer_id": str(mf), "category_id": "",
                "min_stock": "10", "dosage_form": "Capsule", "barcode": "8941100000011", "sku": "SEC-20", "rx_required": "1", "storage_instructions": "Below 25C"}
        self.assertEqual(self.post(c, "/medicines/new", form).status_code, 302)
        m = self.conn.execute("SELECT * FROM medicines WHERE name='Seclo'").fetchone()
        self.assertEqual((m["manufacturer_id"], m["manufacturer"], m["dosage_form"], m["rx_required"]), (mf, "Renata PLC", "Capsule", 1))
        dup = dict(form, name="Seclo 2")
        self.assertEqual(self.post(c, "/medicines/new", dup).status_code, 400)   # duplicate barcode
        self.assertEqual(self.post(c, "/medicines/new", dict(form, name="Other", barcode="1", sku="Z", manufacturer_id="9999")).status_code, 400)
        page = c.get(f"/manufacturers/{mf}").data
        self.assertIn(b"Seclo", page)

    def test_prescription_medicine_requires_confirmation_at_pos(self):
        self.conn.execute("UPDATE medicines SET rx_required=1 WHERE id=?", (self.mid,))
        self.assertEqual(self.sell("staff").status_code, 422)
        self.assertEqual(self.sell("staff", rx_confirmed=True).status_code, 201)

    def test_barcode_search_at_pos(self):
        self.conn.execute("UPDATE medicines SET barcode='123456789' WHERE id=?", (self.mid,))
        res = self.client_for("staff").get("/api/medicines/search?q=123456789").get_json()["results"]
        self.assertEqual([r["id"] for r in res], [self.mid])


class TestNotifications(Base):
    def test_user_can_only_mark_own_notifications(self):
        self.conn.execute("INSERT INTO notifications (user_id, kind, title) VALUES (?,?,?)", (self.users["manager"], "x", "Hello"))
        nid = self.conn.execute("SELECT id FROM notifications").fetchone()[0]
        self.post(self.client_for("staff"), "/notifications/read", {"id": str(nid)})
        self.assertEqual(self.conn.execute("SELECT is_read FROM notifications").fetchone()[0], 0)
        self.post(self.client_for("manager"), "/notifications/read", {"id": str(nid)})
        self.assertEqual(self.conn.execute("SELECT is_read FROM notifications").fetchone()[0], 1)
        self.assertIn(b"Hello", self.client_for("manager").get("/notifications").data)
        self.assertNotIn(b"Hello", self.client_for("staff").get("/notifications").data)

    def test_policy_change_notifies_other_policy_viewers(self):
        self.post(self.client_for("super_admin"), "/discounts/global", {"global_max": "18"})
        n = self.conn.execute("SELECT COUNT(*) FROM notifications WHERE kind='policy'").fetchone()[0]
        self.assertGreaterEqual(n, 2)  # admin + manager
