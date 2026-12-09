"""v0.28 secret patterns (ECC-style pre-submit check): strong, low-false-positive token shapes only.

Used by the PreToolUse guard (no secret is written into a file or put on a command line by an agent) and
by the pipeline (a secret pasted into a ticket is redacted before it reaches any brief). A line holding
`agentickit:allow-secret` is exempt (e.g. a test fixture that must look real)."""
from __future__ import annotations

import re

PATTERNS: list[tuple[str, re.Pattern]] = [
    ("anthropic key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("openai key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{40,}")),
    ("github token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{50,}")),
    ("gitlab token", re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}")),
    ("slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("aws access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("google api key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("stripe secret key", re.compile(r"\b(?:sk|rk)_live_[0-9A-Za-z]{20,}")),
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY-----")),
]
ALLOW = "agentickit:allow-secret"


def find(text: str) -> list[str]:
    """Kinds of secrets in `text` (lines with the allow marker skipped)."""
    out = []
    for ln in (text or "").splitlines():
        if ALLOW in ln:
            continue
        for kind, rx in PATTERNS:
            if rx.search(ln) and kind not in out:
                out.append(kind)
    return out


def redact(text: str) -> tuple[str, list[str]]:
    kinds = []
    lines = []
    for ln in (text or "").splitlines(keepends=True):
        if ALLOW not in ln:
            for kind, rx in PATTERNS:
                if rx.search(ln):
                    ln = rx.sub(f"[REDACTED {kind}]", ln)
                    if kind not in kinds:
                        kinds.append(kind)
        lines.append(ln)
    return "".join(lines), kinds
