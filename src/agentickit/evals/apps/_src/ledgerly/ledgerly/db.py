"""SQLite access and schema migrations.

Schema changes live in ``ledgerly/migrations/NNNN_description.sql`` and are
applied in filename order exactly once per database; applied versions are
recorded in ``schema_migrations``. Once a migration has shipped it is never
edited - add a new, higher-numbered file instead.
"""

import contextlib
import os
import re
import sqlite3

from ledgerly import timeutil

MIGRATIONS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "migrations")
_MIGRATION_RE = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")


def connect(path):
    conn = sqlite3.connect(path, isolation_level=None)  # we manage transactions
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def migration_files(directory=MIGRATIONS_DIR):
    """Return ``[(version, filename), ...]`` sorted by version."""
    found = []
    for name in os.listdir(directory):
        match = _MIGRATION_RE.match(name)
        if match:
            found.append((int(match.group(1)), name))
    found.sort()
    versions = [v for v, _ in found]
    if len(versions) != len(set(versions)):
        raise RuntimeError("duplicate migration version in %s" % directory)
    return found


def applied_versions(conn):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )
    return {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}


def migrate(conn, directory=MIGRATIONS_DIR):
    """Apply pending migrations; returns the list of filenames applied."""
    done = applied_versions(conn)
    applied = []
    for version, name in migration_files(directory):
        if version in done:
            continue
        with open(os.path.join(directory, name), encoding="utf-8") as fh:
            sql = fh.read()
        # executescript() commits implicitly, so wrap it ourselves.
        try:
            conn.executescript("BEGIN;\n" + sql + "\nCOMMIT;")
        except sqlite3.Error:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        conn.execute(
            "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
            (version, name, timeutil.now_iso()),
        )
        applied.append(name)
    return applied


def open_db(path):
    """Connect and bring the schema up to date."""
    conn = connect(path)
    migrate(conn)
    return conn


@contextlib.contextmanager
def transaction(conn):
    """``with transaction(conn): ...`` - commit on success, roll back on error.

    Nested use is fine: inner blocks join the outer transaction.
    """
    if conn.in_transaction:
        yield conn
        return
    conn.execute("BEGIN")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
