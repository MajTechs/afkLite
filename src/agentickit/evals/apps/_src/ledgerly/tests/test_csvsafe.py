import io
import unittest

from ledgerly import csvsafe


class CellTests(unittest.TestCase):
    def test_plain_text_untouched(self):
        self.assertEqual(csvsafe.cell("Acme Traders"), "Acme Traders")

    def test_formula_prefixes_neutralised(self):
        for text in ("=1+1", "+91 98765", "-2+3", "@SUM(A1)", "\tx", "\rx"):
            with self.subTest(text=text):
                self.assertEqual(csvsafe.cell(text), "'" + text)

    def test_numbers_and_none(self):
        self.assertEqual(csvsafe.cell(None), "")
        self.assertEqual(csvsafe.cell(-5), "-5")
        self.assertEqual(csvsafe.cell(42), "42")
        self.assertEqual(csvsafe.cell(True), "true")

    def test_row_and_writer(self):
        buf = io.StringIO()
        csvsafe.writer(buf).writerow(csvsafe.row(["a", "=b", None, 3]))
        self.assertEqual(buf.getvalue(), "a,'=b,,3\n")


if __name__ == "__main__":
    unittest.main()
