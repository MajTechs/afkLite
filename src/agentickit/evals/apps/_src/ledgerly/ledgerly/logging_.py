"""Logging helpers.

Use ``get_logger(__name__)``-style names under the ``ledgerly`` logger.
Never log secrets (API keys, webhook secrets, passwords, peppers). When you
need to say *which* secret was involved, log ``redact(value)`` - it keeps
just enough of the start to tell keys apart and nothing that helps an
attacker.
"""

import logging

ROOT = "ledgerly"
_REDACT_KEEP = 6
_MASK = "…"


def get_logger(name=None):
    if not name or name == ROOT:
        return logging.getLogger(ROOT)
    if name.startswith(ROOT + "."):
        return logging.getLogger(name)
    return logging.getLogger(ROOT + "." + name)


def redact(value, keep=_REDACT_KEEP):
    """``redact("lk_3f9a2c1d_s3cr3t...")`` -> ``"lk_3f9…"``.

    Values too short to safely show a prefix are fully masked.
    """
    if value is None:
        return "<none>"
    text = str(value)
    keep = min(keep, _REDACT_KEEP)
    if len(text) <= keep * 2:
        return _MASK
    return text[:keep] + _MASK


def configure(level="INFO"):
    """Basic stderr logging for the CLI and the dev server."""
    logger = logging.getLogger(ROOT)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logger.addHandler(handler)
    logger.setLevel(level)
    return logger
