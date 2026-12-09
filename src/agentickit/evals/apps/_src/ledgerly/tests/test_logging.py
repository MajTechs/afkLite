import logging
import unittest

from ledgerly import logging_


class RedactTests(unittest.TestCase):
    def test_keeps_short_prefix_only(self):
        key = "lk_0a1b2c3d_" + "S" * 32
        red = logging_.redact(key)
        self.assertTrue(red.startswith("lk_0a1"))
        self.assertNotIn("0a1b2c3d", red)
        self.assertNotIn("SSSS", red)

    def test_short_values_fully_masked(self):
        self.assertEqual(logging_.redact("hunter2"), "…")
        self.assertEqual(logging_.redact(None), "<none>")

    def test_keep_cannot_be_raised(self):
        red = logging_.redact("x" * 50, keep=40)
        self.assertLessEqual(len(red), 7)


class LoggerTests(unittest.TestCase):
    def test_loggers_live_under_ledgerly(self):
        self.assertEqual(logging_.get_logger("api").name, "ledgerly.api")
        self.assertEqual(logging_.get_logger("ledgerly.db").name, "ledgerly.db")
        self.assertEqual(logging_.get_logger().name, "ledgerly")
        self.assertIsInstance(logging_.get_logger("x"), logging.Logger)


if __name__ == "__main__":
    unittest.main()
