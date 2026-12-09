"""Task JSON per slice (UPGRADES §45) — schema, immutable-field checksum, validator, CLI.

Design §3.3 schema 1:
  {"schema": 1, "ticket", "epic", "title", "branch", "feature_switch", "smoke",
   "items": [{"id", "text", "check", "passes": false, "evidence": ""}],
   "sealed": "sha256:..."}

Agents may change ONLY items[*].passes and items[*].evidence. Any other edit changes
the checksum and is caught. The kit seals a file (writes `sealed`) at the first run start;
the done-gate / post-run validation compare against that value.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

MUTABLE_ITEM_FIELDS = ("passes", "evidence")
MIN_EVIDENCE = 12   # an item that passes needs evidence of at least this many chars


def _canonical(doc: dict) -> str:
    """Canonical JSON (sort_keys, no spaces) of the document with every item's
    passes/evidence and the top-level `sealed` field removed, so any OTHER edit is
    detected by the checksum."""
    stripped = {k: v for k, v in doc.items() if k != "sealed"}
    items = []
    for it in stripped.get("items", []) or []:
        items.append({k: v for k, v in it.items() if k not in MUTABLE_ITEM_FIELDS})
    stripped = {**stripped, "items": items}
    return json.dumps(stripped, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def checksum(doc: dict) -> str:
    """sha256 of the canonical (immutable-only) JSON — the seal value, `sha256:<hex>`."""
    return "sha256:" + hashlib.sha256(_canonical(doc).encode("utf-8")).hexdigest()


def load(path: Path | str) -> dict | None:
    p = Path(path)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def seal(path: Path | str, force: bool = False) -> dict:
    """Write the `sealed` checksum into the file. Idempotent when the file is already
    sealed with the matching value; refuses a tampered document (sealed present but wrong)
    unless force. Returns {ok, sealed, changed, error?}."""
    p = Path(path)
    doc = load(p)
    if doc is None:
        return {"ok": False, "error": "task JSON not found or not valid JSON", "sealed": None,
                "changed": False}
    want = checksum(doc)
    have = doc.get("sealed")
    if have == want:
        return {"ok": True, "sealed": want, "changed": False}
    if have and not force:
        return {"ok": False, "error": "immutable fields changed (checksum mismatch) — "
                "refusing to re-seal without --force", "sealed": want, "changed": False}
    doc["sealed"] = want
    try:
        p.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError as e:
        return {"ok": False, "error": f"could not write {p}: {e}", "sealed": want, "changed": False}
    return {"ok": True, "sealed": want, "changed": True}


def validate(path: Path | str, expect_sealed: str | None = None) -> dict:
    """{ok, problems[], items_total, items_passed, missing_evidence[], sealed, checksum}.

    Problems: not valid JSON / task JSON not found / items missing or empty /
    item <id>: text missing / immutable fields changed (checksum mismatch) /
    item <id>: passes true without evidence."""
    p = Path(path)
    problems: list[str] = []
    if not p.exists():
        return {"ok": False, "problems": ["task JSON not found"], "items_total": 0,
                "items_passed": 0, "missing_evidence": [], "sealed": None, "checksum": None}
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {"ok": False, "problems": ["not valid JSON"], "items_total": 0,
                "items_passed": 0, "missing_evidence": [], "sealed": None, "checksum": None}

    have_sealed = doc.get("sealed")
    computed = checksum(doc)
    # checksum mismatch: the sealed value (or the expected one) disagrees with the
    # immutable content now on disk.
    baseline = expect_sealed or have_sealed
    if baseline and baseline != computed:
        problems.append("immutable fields changed (checksum mismatch)")

    items = doc.get("items")
    total = passed = 0
    missing_evidence: list[str] = []
    if not isinstance(items, list) or not items:
        problems.append("items missing or empty")
    else:
        for it in items:
            iid = str(it.get("id") or "?")
            total += 1
            if not str(it.get("text") or "").strip():
                problems.append(f"item {iid}: text missing")
            if it.get("passes"):
                passed += 1
                ev = str(it.get("evidence") or "")
                if len(ev.strip()) < MIN_EVIDENCE:
                    problems.append(f"item {iid}: passes true without evidence")
                    missing_evidence.append(iid)
    return {"ok": not problems, "problems": problems, "items_total": total,
            "items_passed": passed, "missing_evidence": missing_evidence,
            "sealed": have_sealed, "checksum": computed}


def all_green(path: Path | str, expect_sealed: str | None = None) -> bool:
    v = validate(path, expect_sealed)
    return v["ok"] and v["items_total"] > 0 and v["items_passed"] == v["items_total"]


def summary(path: Path | str) -> str:
    """`A1 [x] text  check: ...` lines + a `smoke:` line, for the ticket package / prompt."""
    doc = load(path)
    if doc is None:
        return "(no task JSON)"
    lines = []
    for it in doc.get("items", []) or []:
        box = "[x]" if it.get("passes") else "[ ]"
        chk = f"  check: {it.get('check')}" if it.get("check") else ""
        lines.append(f"{it.get('id', '?')} {box} {it.get('text', '')}{chk}")
    sm = doc.get("smoke")
    if sm:
        lines.append(f"smoke: {sm}")
    return "\n".join(lines) if lines else "(no items)"


def lint(path: Path | str) -> dict:
    """Slice-plan lint (UPGRADES §56.16): schema, unique ids, every item's `check` names a
    real test/command (non-placeholder), size sanity, feature switch named. `path` may be a
    single task JSON or a directory of them. {ok, problems: {file: [..]}}."""
    p = Path(path)
    files = sorted(p.glob("*.task.json")) if p.is_dir() else [p]
    problems: dict[str, list[str]] = {}
    placeholder = re.compile(r"^\s*(tbd|todo|xxx|\?+|n/?a|fixme)\s*$", re.I)
    for f in files:
        probs: list[str] = []
        doc = load(f)
        if doc is None:
            problems[str(f)] = ["not valid JSON / not found"]
            continue
        if doc.get("schema") != 1:
            probs.append(f"schema must be 1 (got {doc.get('schema')!r})")
        if not str(doc.get("ticket") or "").strip():
            probs.append("ticket missing")
        if not str(doc.get("feature_switch") or "").strip():
            probs.append("feature_switch not named")
        items = doc.get("items")
        if not isinstance(items, list) or not items:
            probs.append("no items")
        else:
            if len(items) > 12:
                probs.append(f"{len(items)} items — slice may be too big (>12)")
            ids = [str(it.get("id") or "") for it in items]
            dupes = {i for i in ids if ids.count(i) > 1 and i}
            if dupes:
                probs.append("duplicate item ids: " + ", ".join(sorted(dupes)))
            for it in items:
                iid = it.get("id") or "?"
                if not str(it.get("text") or "").strip():
                    probs.append(f"item {iid}: text missing")
                chk = str(it.get("check") or "").strip()
                if not chk:
                    probs.append(f"item {iid}: check missing (must name a real test/command)")
                elif placeholder.match(chk):
                    probs.append(f"item {iid}: check is a placeholder ({chk!r})")
        if probs:
            problems[str(f)] = probs
    return {"ok": not problems, "problems": problems, "files": len(files)}


def passes_signature(path: Path | str) -> str:
    """A compact signature of every item's passes-state, for the stuck detector's
    progress tracking (a flip of any item = progress)."""
    doc = load(path)
    if doc is None:
        return ""
    return ",".join(f"{it.get('id')}={1 if it.get('passes') else 0}"
                    for it in doc.get("items", []) or [])


# --- CLI (afk taskjson seal|check|summary <path> [--force]) ---

def cli(argv: list[str]) -> int:
    """`check` exit 1 = invalid, 2 = valid but not every item passes, 0 = all green."""
    if not argv:
        print("usage: afk taskjson seal|check|summary|lint <path> [--force]")
        return 2
    cmd = argv[0]
    force = "--force" in argv
    rest = [a for a in argv[1:] if a != "--force"]
    if not rest:
        print(f"taskjson {cmd}: a path is required")
        return 2
    path = rest[0]
    if cmd == "seal":
        r = seal(path, force=force)
        if r["ok"]:
            print(f"sealed: {r['sealed']}" + ("" if r["changed"] else " (unchanged)"))
            return 0
        print(f"seal failed: {r.get('error')}")
        return 1
    if cmd == "summary":
        print(summary(path))
        return 0
    if cmd == "lint":
        r = lint(path)
        for fn, probs in r["problems"].items():
            print(f"{fn}:")
            for pr in probs:
                print(f"  - {pr}")
        if r["ok"]:
            print(f"lint OK ({r['files']} file(s))")
            return 0
        return 1
    if cmd == "check":
        v = validate(path)
        for p in v["problems"]:
            print(f"- {p}")
        if not v["ok"]:
            return 1
        print(f"valid: {v['items_passed']}/{v['items_total']} items pass; sealed={v['sealed']}")
        return 0 if (v["items_total"] and v["items_passed"] == v["items_total"]) else 2
    print(f"taskjson: unknown command {cmd!r}")
    return 2
