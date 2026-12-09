"""Runtime configuration.

Everything that differs between deployments - and every secret - comes from
environment variables prefixed with ``LEDGERLY_``. Nothing secret is ever
written into the source tree; add a field here and read it from the
environment instead.

Call :func:`load` when you need the config (do not cache it at import time:
tests change the environment between cases).
"""

import os
from dataclasses import dataclass, replace

ENV_PREFIX = "LEDGERLY_"


@dataclass(frozen=True)
class Config:
    db_path: str = "ledgerly.sqlite3"
    # Mixed into API key hashes. Rotating it invalidates every key.
    key_pepper: str = ""
    default_tax_bps: int = 1800  # 18% GST
    default_currency: str = "INR"
    host: str = "127.0.0.1"
    port: int = 8040
    log_level: str = "INFO"


def env(name, default=None):
    """Read ``LEDGERLY_<name>`` from the environment."""
    return os.environ.get(ENV_PREFIX + name, default)


def _int(name, default):
    raw = env(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError("%s%s must be an integer, got %r" % (ENV_PREFIX, name, raw))


def load(**overrides):
    """Build a :class:`Config` from the environment, then apply overrides."""
    base = Config()
    cfg = Config(
        db_path=env("DB", base.db_path),
        key_pepper=env("KEY_PEPPER", base.key_pepper),
        default_tax_bps=_int("DEFAULT_TAX_BPS", base.default_tax_bps),
        default_currency=env("DEFAULT_CURRENCY", base.default_currency),
        host=env("HOST", base.host),
        port=_int("PORT", base.port),
        log_level=env("LOG_LEVEL", base.log_level),
    )
    if overrides:
        cfg = replace(cfg, **overrides)
    return cfg
