"""v0.80.51: phone pairing failed with "attempted relative import beyond top-level package" — the remote plugin imported
the QR, shift-report and suggestion modules with five dots. Every relative import in the kit must resolve inside the
package (a plugin at plugins/<name>/__init__.py reaches the package with three dots)."""
from __future__ import annotations

import ast
import importlib.util
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[2] / "src" / "agentickit"


class RelativeImports(unittest.TestCase):
    def test_every_relative_import_resolves(self):
        bad = []
        for f in PKG.rglob("*.py"):
            if "__pycache__" in f.parts:
                continue
            rel = f.relative_to(PKG.parent)
            parts = list(rel.with_suffix("").parts)
            pkg_parts = parts[:-1] if parts[-1] != "__init__" else parts[:-1]
            if parts[-1] == "__init__":
                pkg_parts = parts[:-1]
            for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ImportFrom) and node.level:
                    if node.level > len(pkg_parts):
                        bad.append(f"{rel}:{node.lineno} level {node.level}")
                        continue
                    base = pkg_parts[:len(pkg_parts) - node.level + 1]
                    target = ".".join(base + ([node.module] if node.module else []))
                    names = [target] if node.module else [".".join(base + [a.name]) for a in node.names]
                    for t in names:
                        try:
                            ok = importlib.util.find_spec(t) is not None
                        except (ModuleNotFoundError, ValueError):
                            ok = False
                        if not ok and node.module:   # `from .x import y`: y may be a name in x, x must exist
                            bad.append(f"{rel}:{node.lineno} {t}")
        self.assertEqual(bad, [])



if __name__ == "__main__":
    unittest.main()
