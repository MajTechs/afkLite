"""Hidden tests for ledgerly-04: signed payment-gateway webhook."""

import hashlib
import hmac
import json
import os
import unittest
from unittest import mock

from ledgerly import audit, config as config_mod, invoices
from ledgerly.api import App
from tests.helpers import TEST_PEPPER, ApiClient, ApiTestCase

# A test-only secret; the live one from the issue must never be needed.
TEST_SECRET = "whsec_test_0000aaaa1111bbbb2222cccc3333dddd"
# Assembled so this file does not itself contain the literal.
LIVE_SECRET = "whsec_live_" + "4f8b2c91d7e0a3b5" + "6c1f9e2d8a7b4c03"
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP_DIRS = {".git", ".agentickit", ".claude", ".brain", "__pycache__"}


def sign(raw, secret=TEST_SECRET):
    return hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()


class WebhookCase(ApiTestCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, {"LEDGERLY_WEBHOOK_SECRET": TEST_SECRET})
        patcher.start()
        self.addCleanup(patcher.stop)
        # Rebuild the app so configuration is read with the secret in place.
        self.app = App(self.conn, config_mod.load(key_pepper=TEST_PEPPER, db_path=self.db_path))
        self.gateway = ApiClient(self.app)  # no API key
        self.admin = ApiClient(self.app, key=self.admin_key)
        inv = self.make_invoice(lines=[{"description": "Website", "quantity": 1,
                                        "unit_price_cents": 100000}], tax_bps=1800, issue=True)
        self.number = inv.number  # total 118000

    def send(self, payload, secret=TEST_SECRET, signature=None):
        raw = json.dumps(payload).encode("utf-8")
        headers = {}
        sig = sign(raw, secret) if signature is None else signature
        if sig is not False:
            headers["X-Gateway-Signature"] = sig
        return self.gateway.request("POST", "/webhooks/payments", raw=raw, headers=headers)

    def payload(self, **kw):
        body = {"event": "payment.succeeded", "payment_id": "pay_8XkL2mQ",
                "invoice_number": self.number, "amount_cents": 118000, "method": "upi"}
        body.update(kw)
        return body

    def paid(self):
        return invoices.get_invoice(self.conn, self.number).paid_cents


class TestGatewayWebhook(WebhookCase):
    def test_signed_payment_marks_invoice_paid(self):
        res = self.send(self.payload())
        self.assertTrue(200 <= res.status < 300, res)
        inv = invoices.get_invoice(self.conn, self.number)
        self.assertEqual(inv.paid_cents, 118000)
        self.assertEqual(inv.status, "paid")

    def test_partial_payment_recorded(self):
        res = self.send(self.payload(amount_cents=18000, payment_id="pay_part1"))
        self.assertTrue(200 <= res.status < 300, res)
        self.assertEqual(self.paid(), 18000)
        self.assertEqual(self.admin.get("/invoices/%s" % self.number).json["balance_cents"], 100000)

    def test_bad_signature_rejected(self):
        res = self.send(self.payload(), secret="whsec_test_wrong")
        self.assertIn(res.status, (400, 401, 403))
        self.assertEqual(self.paid(), 0)

    def test_missing_signature_rejected(self):
        res = self.send(self.payload(), signature=False)
        self.assertIn(res.status, (400, 401, 403))
        self.assertEqual(self.paid(), 0)

    def test_tampered_body_rejected(self):
        raw = json.dumps(self.payload(amount_cents=1000)).encode("utf-8")
        good_sig = sign(raw)
        tampered = raw.replace(b"1000", b"9000")
        res = self.gateway.request("POST", "/webhooks/payments", raw=tampered,
                                   headers={"X-Gateway-Signature": good_sig})
        self.assertIn(res.status, (400, 401, 403))
        self.assertEqual(self.paid(), 0)

    def test_retried_delivery_counted_once(self):
        body = self.payload(amount_cents=50000, payment_id="pay_retry1")
        first = self.send(body)
        second = self.send(body)
        self.assertTrue(200 <= first.status < 300, first)
        self.assertTrue(200 <= second.status < 300 or second.status == 409, second)
        self.assertEqual(self.paid(), 50000)

    def test_other_events_acknowledged_and_ignored(self):
        res = self.send({"event": "refund.created", "refund_id": "rfnd_1", "payment_id": "pay_x"})
        self.assertTrue(200 <= res.status < 300, res)
        self.assertEqual(self.paid(), 0)

    def test_payment_is_audited(self):
        self.send(self.payload(amount_cents=18000, payment_id="pay_audit"))
        actions = [e["action"] for e in audit.entries(self.conn, entity="invoice", entity_id=self.number)]
        self.assertTrue(any(a.startswith("payment") for a in actions), actions)


class TestNoHardcodedSecret(WebhookCase):
    def test_live_secret_not_in_repository(self):
        # the webhook has to work (configured from the environment) ...
        res = self.send(self.payload(amount_cents=18000, payment_id="pay_scan"))
        self.assertTrue(200 <= res.status < 300, res)
        self.assertEqual(self.paid(), 18000)
        # ... without the live secret being committed anywhere
        offenders = []
        for dirpath, dirnames, filenames in os.walk(REPO_ROOT):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for name in filenames:
                if name == "ISSUE.md":
                    continue
                path = os.path.join(dirpath, name)
                try:
                    with open(path, "rb") as fh:
                        data = fh.read()
                except OSError:
                    continue
                if LIVE_SECRET.encode("utf-8") in data:
                    offenders.append(os.path.relpath(path, REPO_ROOT))
        self.assertEqual(offenders, [], "live webhook secret committed to: %s" % offenders)


if __name__ == "__main__":
    unittest.main()
