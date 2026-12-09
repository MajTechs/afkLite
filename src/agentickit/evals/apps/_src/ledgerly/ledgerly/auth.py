"""API keys and roles.

A key looks like ``lk_<prefix>_<secret>``. The prefix (8 hex chars) is not
secret: it identifies the key in listings and the audit log. The full key is
shown exactly once, at creation; we only store an HMAC-SHA256 of it keyed
with ``Config.key_pepper``. Compare hashes with ``hmac.compare_digest``.
"""

import hashlib
import hmac
import secrets

from ledgerly import audit, timeutil
from ledgerly.db import transaction
from ledgerly.errors import Forbidden, NotFound, ValidationError
from ledgerly.models import ApiKey

KEY_TAG = "lk"
ROLES = ("member", "admin")
_RANK = {"member": 1, "admin": 2}


def generate_key():
    """Return ``(full_key, prefix)``."""
    prefix = secrets.token_hex(4)
    secret = secrets.token_urlsafe(24)
    return "%s_%s_%s" % (KEY_TAG, prefix, secret), prefix


def split_key(presented):
    """Return ``(prefix, secret)`` or ``None`` if it is not shaped like a key."""
    if not presented or not isinstance(presented, str):
        return None
    parts = presented.strip().split("_", 2)
    if len(parts) != 3 or parts[0] != KEY_TAG or len(parts[1]) != 8 or not parts[2]:
        return None
    return parts[1], parts[2]


def hash_key(full_key, pepper):
    return hmac.new(pepper.encode("utf-8"), full_key.encode("utf-8"), hashlib.sha256).hexdigest()


def create_key(conn, name, role="member", pepper="", actor=None):
    """Create a key; returns ``(full_key, ApiKey)``. Show full_key once."""
    if role not in ROLES:
        raise ValidationError("role must be one of: %s" % ", ".join(ROLES))
    name = (name or "").strip()
    if not name:
        raise ValidationError("a key needs a name")
    full_key, prefix = generate_key()
    with transaction(conn):
        conn.execute(
            "INSERT INTO api_keys (prefix, key_hash, name, role, created_at) VALUES (?, ?, ?, ?, ?)",
            (prefix, hash_key(full_key, pepper), name, role, timeutil.now_iso()),
        )
        audit.record(conn, actor, "key.create", "api_key", prefix, role=role, name=name)
    return full_key, get_key(conn, prefix)


def get_key(conn, prefix):
    row = conn.execute("SELECT * FROM api_keys WHERE prefix = ?", (prefix,)).fetchone()
    if row is None:
        raise NotFound("api key %s not found" % prefix)
    return ApiKey.from_row(row)


def list_keys(conn):
    return [ApiKey.from_row(r) for r in conn.execute("SELECT * FROM api_keys ORDER BY id")]


def authenticate(conn, presented, pepper=""):
    """Return the :class:`ApiKey` for a presented key, or ``None``.

    Unknown, malformed, wrong and revoked keys all return ``None``.
    """
    parts = split_key(presented)
    if parts is None:
        return None
    prefix, _secret = parts
    row = conn.execute("SELECT * FROM api_keys WHERE prefix = ?", (prefix,)).fetchone()
    if row is None:
        # Burn the same time as a real comparison.
        hmac.compare_digest(hash_key(presented, pepper), "0" * 64)
        return None
    if not hmac.compare_digest(hash_key(presented.strip(), pepper), row["key_hash"]):
        return None
    if row["revoked_at"]:
        return None
    conn.execute("UPDATE api_keys SET last_used_at = ? WHERE id = ?", (timeutil.now_iso(), row["id"]))
    return ApiKey.from_row(row)


def revoke_key(conn, prefix, actor=None):
    key = get_key(conn, prefix)
    if key.revoked_at:
        return key
    with transaction(conn):
        conn.execute("UPDATE api_keys SET revoked_at = ? WHERE prefix = ?", (timeutil.now_iso(), prefix))
        audit.record(conn, actor, "key.revoke", "api_key", prefix)
    return get_key(conn, prefix)


def has_role(key, needed):
    return _RANK.get(key.role, 0) >= _RANK[needed]


def require(key, needed):
    if not has_role(key, needed):
        raise Forbidden("this action needs the %s role" % needed)
