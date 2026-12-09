import unittest

from tests.helpers import ApiTestCase


class ApiBasics(ApiTestCase):
    def test_health_is_public(self):
        res = self.anon.get("/health")
        self.assertEqual(res.status, 200)
        self.assertEqual(res.json, {"ok": True})

    def test_auth_required(self):
        self.assertEqual(self.anon.get("/customers").status, 401)
        self.assertEqual(self.anon.get("/customers", key="lk_deadbeef_wrong").status, 401)

    def test_x_api_key_header(self):
        res = self.anon.get("/customers", headers={"X-Api-Key": self.member_key})
        self.assertEqual(res.status, 200)

    def test_unknown_route_and_method(self):
        self.assertEqual(self.client.get("/nope").status, 404)
        res = self.client.request("PUT", "/customers")
        self.assertEqual(res.status, 405)
        self.assertIn("GET", res.json["allowed"])

    def test_bad_json(self):
        res = self.client.request("POST", "/customers", raw=b"{nope")
        self.assertEqual(res.status, 400)
        self.assertIn("JSON", res.json["error"])


class CustomerApi(ApiTestCase):
    def test_create_list_get_update(self):
        res = self.member.post("/customers", {"name": "Kapoor Studio", "email": "hi@kapoor.example"})
        self.assertEqual(res.status, 201)
        cid = res.json["id"]
        self.assertEqual(self.member.get("/customers/%d" % cid).json["name"], "Kapoor Studio")
        names = [c["name"] for c in self.member.get("/customers").json["customers"]]
        self.assertEqual(names, ["Kapoor Studio"])
        res = self.member.patch("/customers/%d" % cid, {"notes": "Net 15"})
        self.assertEqual(res.json["notes"], "Net 15")

    def test_validation_error_is_400(self):
        res = self.member.post("/customers", {"name": ""})
        self.assertEqual(res.status, 400)
        self.assertIn("name", res.json["error"])

    def test_missing_customer_is_404(self):
        self.assertEqual(self.member.get("/customers/77").status, 404)


class InvoiceApi(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.cid = self.member.post("/customers", {"name": "Mehta Foods"}).json["id"]

    def create(self, **extra):
        body = {"customer_id": self.cid,
                "lines": [{"description": "Menu design", "quantity": 1, "unit_price_cents": 300000}]}
        body.update(extra)
        res = self.member.post("/invoices", body)
        self.assertEqual(res.status, 201, res.body)
        return res.json

    def test_create_uses_default_tax(self):
        inv = self.create()
        self.assertEqual(inv["tax_bps"], 1800)
        self.assertEqual(inv["total_cents"], 354000)
        self.assertEqual(inv["status"], "draft")

    def test_issue_pay_flow(self):
        number = self.create(tax_bps=0)["number"]
        self.assertEqual(self.member.post("/invoices/%s/issue" % number).json["status"], "issued")
        res = self.member.post("/invoices/%s/payments" % number, {"amount_cents": 300000, "method": "upi"})
        self.assertEqual(res.status, 201)
        self.assertEqual(res.json["invoice"]["status"], "paid")
        pays = self.member.get("/invoices/%s/payments" % number).json["payments"]
        self.assertEqual([p["amount_cents"] for p in pays], [300000])

    def test_void_needs_admin(self):
        number = self.create()["number"]
        self.assertEqual(self.member.post("/invoices/%s/void" % number).status, 403)
        res = self.client.post("/invoices/%s/void" % number, {"reason": "typo"})
        self.assertEqual(res.status, 200)
        self.assertEqual(res.json["status"], "void")

    def test_list_filters(self):
        self.create()
        number = self.create()["number"]
        self.member.post("/invoices/%s/issue" % number)
        self.assertEqual(len(self.member.get("/invoices").json["invoices"]), 2)
        issued = self.member.get("/invoices?status=issued").json["invoices"]
        self.assertEqual([i["number"] for i in issued], [number])
        self.assertEqual(self.member.get("/invoices?status=bogus").status, 400)

    def test_conflict_is_409(self):
        number = self.create()["number"]
        self.member.post("/invoices/%s/issue" % number)
        self.assertEqual(self.member.post("/invoices/%s/issue" % number).status, 409)


class KeysAndAuditApi(ApiTestCase):
    def test_admin_manages_keys(self):
        res = self.client.post("/keys", {"name": "ci", "role": "member"})
        self.assertEqual(res.status, 201)
        new_key = res.json["key"]
        self.assertEqual(self.anon.get("/customers", key=new_key).status, 200)
        listed = self.client.get("/keys").json["keys"]
        self.assertTrue(all("key" not in k and "key_hash" not in k for k in listed))
        self.assertEqual(self.client.delete("/keys/%s" % res.json["prefix"]).status, 200)
        self.assertEqual(self.anon.get("/customers", key=new_key).status, 401)

    def test_members_cannot_manage_keys_or_read_audit(self):
        self.assertEqual(self.member.post("/keys", {"name": "x"}).status, 403)
        self.assertEqual(self.member.get("/audit").status, 403)

    def test_audit_records_actor(self):
        self.member.post("/customers", {"name": "Audit Me"})
        entries = self.client.get("/audit").json["entries"]
        create = [e for e in entries if e["action"] == "customer.create"][0]
        self.assertTrue(create["actor"].startswith("key:"))


if __name__ == "__main__":
    unittest.main()
