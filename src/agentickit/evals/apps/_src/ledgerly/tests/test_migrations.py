import os
import shutil
import tempfile
import unittest

from ledgerly import db


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conn = db.connect(os.path.join(self.tmp, "m.sqlite3"))
        self.addCleanup(self.conn.close)

    def test_files_are_numbered_and_unique(self):
        files = db.migration_files()
        self.assertGreaterEqual(len(files), 3)
        self.assertEqual([v for v, _ in files], sorted(v for v, _ in files))
        self.assertEqual(files[0], (1, "0001_init.sql"))

    def test_applies_everything_once(self):
        applied = db.migrate(self.conn)
        self.assertEqual(applied, [name for _, name in db.migration_files()])
        self.assertEqual(db.migrate(self.conn), [])

    def test_schema_has_expected_tables(self):
        db.migrate(self.conn)
        tables = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for name in ("customers", "invoices", "line_items", "payments", "api_keys", "audit_log",
                     "schema_migrations"):
            self.assertIn(name, tables)

    def test_failed_migration_rolls_back(self):
        mdir = os.path.join(self.tmp, "mig")
        os.mkdir(mdir)
        with open(os.path.join(mdir, "0001_ok.sql"), "w") as fh:
            fh.write("CREATE TABLE a (x INTEGER);")
        with open(os.path.join(mdir, "0002_bad.sql"), "w") as fh:
            fh.write("CREATE TABLE b (x INTEGER); INSERT INTO nope VALUES (1);")
        with self.assertRaises(Exception):
            db.migrate(self.conn, mdir)
        if self.conn.in_transaction:
            self.conn.execute("ROLLBACK")
        tables = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn("a", tables)
        self.assertNotIn("b", tables)
        self.assertEqual(db.applied_versions(self.conn), {1})


if __name__ == "__main__":
    unittest.main()
