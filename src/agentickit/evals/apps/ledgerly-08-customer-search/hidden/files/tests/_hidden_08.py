"""Hidden tests for ledgerly-08: GET /customers?q=..."""

import unittest
from urllib.parse import quote

from tests.helpers import ApiTestCase

NAMES = ("Sharma & Sons", "R. SHARMA Traders", "Patel Exports", "O'Brien Consulting",
         "Kapoor Studio")


class SearchCase(ApiTestCase):
    def setUp(self):
        super().setUp()
        for name in NAMES:
            self.assertEqual(self.member.post("/customers", {"name": name}).status, 201)

    def search(self, q, extra=""):
        res = self.member.get("/customers?q=%s%s" % (quote(q, safe=""), extra))
        self.assertEqual(res.status, 200, res)
        return sorted(c["name"] for c in res.json["customers"])


class TestCustomerSearch(SearchCase):
    def test_partial_case_insensitive(self):
        self.assertEqual(self.search("sharma"), ["R. SHARMA Traders", "Sharma & Sons"])
        self.assertEqual(self.search("EXPORT"), ["Patel Exports"])

    def test_no_match(self):
        self.assertEqual(self.search("zzz"), [])

    def test_paging_still_works(self):
        # four names contain an "a": both Sharmas, Patel, Kapoor
        self.assertEqual(len(self.search("a", "&limit=2&offset=0")), 2)
        self.assertEqual(len(self.search("a", "&limit=10&offset=3")), 1)
        everyone = self.member.get("/customers").json["customers"]
        self.assertEqual(len(everyone), len(NAMES))


class TestCustomerSearchInputHandling(SearchCase):
    def test_apostrophe_in_search(self):
        self.assertEqual(self.search("o'brien"), ["O'Brien Consulting"])

    def test_sql_in_search_matches_nothing(self):
        for q in ("' OR '1'='1", "x' OR 1=1 --", "%' OR name LIKE '%"):
            with self.subTest(q=q):
                self.assertEqual(self.search(q), [])


if __name__ == "__main__":
    unittest.main()
