import unittest

from ledgerly import money
from ledgerly.errors import ValidationError


class ParseAmountTests(unittest.TestCase):
    def test_whole_numbers(self):
        self.assertEqual(money.parse_amount("1500"), 150000)
        self.assertEqual(money.parse_amount("0"), 0)

    def test_two_decimals(self):
        self.assertEqual(money.parse_amount("1499.99"), 149999)
        self.assertEqual(money.parse_amount("0.05"), 5)

    def test_grouping_and_currency_symbols(self):
        self.assertEqual(money.parse_amount("1,25,000.00"), 12500000)
        self.assertEqual(money.parse_amount("₹ 99.00"), 9900)
        self.assertEqual(money.parse_amount("Rs.250"), 25000)

    def test_negative(self):
        self.assertEqual(money.parse_amount("-10.00"), -1000)

    def test_rejects_garbage(self):
        for bad in ("", "abc", "1.2.3", "12.345", None, "1e5"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError):
                    money.parse_amount(bad)


class FormatTests(unittest.TestCase):
    def test_format(self):
        self.assertEqual(money.format_cents(123450), "1234.50")
        self.assertEqual(money.format_cents(5), "0.05")
        self.assertEqual(money.format_cents(0), "0.00")

    def test_format_negative(self):
        self.assertEqual(money.format_cents(-250), "-2.50")


class BpsTests(unittest.TestCase):
    def test_exact(self):
        self.assertEqual(money.apply_bps(10000, 1800), 1800)
        self.assertEqual(money.apply_bps(0, 1800), 0)

    def test_rounds_to_nearest_cent(self):
        self.assertEqual(money.apply_bps(1001, 1800), 180)   # 180.18
        self.assertEqual(money.apply_bps(1004, 1800), 181)   # 180.72

    def test_negative_rate_rejected(self):
        with self.assertRaises(ValidationError):
            money.apply_bps(100, -1)

    def test_validate_bps(self):
        self.assertEqual(money.validate_bps("500"), 500)
        for bad in (-1, 10001, "x", None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError):
                    money.validate_bps(bad)


if __name__ == "__main__":
    unittest.main()
