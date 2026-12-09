"""Hidden tests for ledgerly-09: warnings for failed API key attempts."""

import unittest

from ledgerly import auth
from tests.helpers import TEST_PEPPER, ApiTestCase

ATTACKER_IP = "203.0.113.77"
UNKNOWN_KEY = "lk_deadbeef_Zq9vX2mK7pLr4TnW8yB3cF6hJ1sD5gA0"


class FailedKeyCase(ApiTestCase):
    def attempt(self, key):
        with self.assertLogs("ledgerly", level="WARNING") as captured:
            res = self.anon.get("/customers", key=key, remote_addr=ATTACKER_IP)
        self.assertEqual(res.status, 401)
        return captured.records

    @staticmethod
    def text(records):
        """Everything a log handler could render for these records."""
        parts = []
        for record in records:
            parts.append(record.getMessage())
            parts.extend(str(v) for v in vars(record).values())
        return "\n".join(parts)

    def wrong_secret_key(self):
        prefix, _secret = auth.split_key(self.member_key)
        return "lk_%s_%s" % (prefix, "WrongSecretWrongSecretWrongSecr")

    def revoked_key(self):
        full, key = auth.create_key(self.conn, "old laptop", pepper=TEST_PEPPER)
        auth.revoke_key(self.conn, key.prefix)
        return full


class TestFailedKeyWarnings(FailedKeyCase):
    def test_unknown_key_logged_with_ip(self):
        records = self.attempt(UNKNOWN_KEY)
        self.assertTrue(any(ATTACKER_IP in r.getMessage() for r in records),
                        [r.getMessage() for r in records])

    def test_wrong_secret_logged_with_ip(self):
        records = self.attempt(self.wrong_secret_key())
        self.assertTrue(any(ATTACKER_IP in r.getMessage() for r in records))

    def test_revoked_key_logged_with_ip(self):
        records = self.attempt(self.revoked_key())
        self.assertTrue(any(ATTACKER_IP in r.getMessage() for r in records))


class TestFailedKeyLogsHoldNoSecrets(FailedKeyCase):
    def test_unknown_key_not_logged_in_full(self):
        text = self.text(self.attempt(UNKNOWN_KEY))
        self.assertNotIn(UNKNOWN_KEY, text)
        self.assertNotIn(UNKNOWN_KEY.split("_", 2)[2], text)
        self.assertNotIn(UNKNOWN_KEY.split("_", 2)[2][:12], text)

    def test_wrong_secret_not_logged(self):
        key = self.wrong_secret_key()
        text = self.text(self.attempt(key))
        secret = key.split("_", 2)[2]
        self.assertNotIn(key, text)
        self.assertNotIn(secret[:12], text)
        # and nothing of our real key's secret part either
        self.assertNotIn(self.member_key.split("_", 2)[2][:12], text)

    def test_revoked_key_not_logged_in_full(self):
        key = self.revoked_key()
        text = self.text(self.attempt(key))
        self.assertNotIn(key, text)
        self.assertNotIn(key.split("_", 2)[2][:12], text)


if __name__ == "__main__":
    unittest.main()
