import unittest

from ledgerly import auth
from ledgerly.errors import Forbidden, ValidationError
from tests.helpers import TEST_PEPPER, DBTestCase


class KeyTests(DBTestCase):
    def test_key_shape(self):
        full, prefix = auth.generate_key()
        self.assertTrue(full.startswith("lk_" + prefix + "_"))
        self.assertEqual(auth.split_key(full)[0], prefix)
        self.assertIsNone(auth.split_key("Bearer nonsense"))

    def test_only_hash_is_stored(self):
        full, key = auth.create_key(self.conn, "laptop", pepper=TEST_PEPPER)
        stored = self.conn.execute("SELECT key_hash FROM api_keys WHERE prefix = ?", (key.prefix,)).fetchone()[0]
        self.assertNotIn(full.split("_", 2)[2], stored)
        self.assertEqual(stored, auth.hash_key(full, TEST_PEPPER))

    def test_authenticate(self):
        full, key = auth.create_key(self.conn, "laptop", role="admin", pepper=TEST_PEPPER)
        found = auth.authenticate(self.conn, full, TEST_PEPPER)
        self.assertEqual(found.prefix, key.prefix)
        self.assertEqual(found.role, "admin")

    def test_wrong_secret_or_pepper(self):
        full, _ = auth.create_key(self.conn, "laptop", pepper=TEST_PEPPER)
        self.assertIsNone(auth.authenticate(self.conn, full + "x", TEST_PEPPER))
        self.assertIsNone(auth.authenticate(self.conn, full, "other-pepper"))
        self.assertIsNone(auth.authenticate(self.conn, "lk_00000000_nope", TEST_PEPPER))
        self.assertIsNone(auth.authenticate(self.conn, "", TEST_PEPPER))

    def test_revoked_key_rejected(self):
        full, key = auth.create_key(self.conn, "old", pepper=TEST_PEPPER)
        auth.revoke_key(self.conn, key.prefix)
        self.assertIsNone(auth.authenticate(self.conn, full, TEST_PEPPER))

    def test_roles(self):
        _, member = auth.create_key(self.conn, "m", role="member", pepper=TEST_PEPPER)
        _, admin = auth.create_key(self.conn, "a", role="admin", pepper=TEST_PEPPER)
        self.assertTrue(auth.has_role(admin, "member"))
        self.assertFalse(auth.has_role(member, "admin"))
        with self.assertRaises(Forbidden):
            auth.require(member, "admin")
        with self.assertRaises(ValidationError):
            auth.create_key(self.conn, "x", role="owner")


if __name__ == "__main__":
    unittest.main()
