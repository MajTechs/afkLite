"""learnings (plugin) v0.62.1: its dashboard scripts are served only when it is on; its settings, config defaults and
brief services come from the plugin — dropped with the feature by `afk strip`."""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path


def _w(cfg: str = "") -> Path:
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    (w / "BACKLOG.md").write_text("## E1 — x\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=w, check=True)
    return w


class PluginUi(unittest.TestCase):
    def _app(self, w):
        from agentickit import daemon as D
        old = os.getcwd(); os.chdir(w)
        try:
            return D.build_app()
        finally:
            os.chdir(old)

    def test_scripts_follow_the_switch(self):
        from fastapi.testclient import TestClient
        with TestClient(self._app(_w())) as c:
            d = c.get("/api/plugins/ui?page=index").json()
            self.assertTrue(any("/plugin-ui/learnings/index.js" in u for u in d["js"]))
            self.assertTrue(any("/plugin-ui/learnings/index.css" in u for u in d["css"]))
            self.assertEqual(c.get("/plugin-ui/learnings/index.js").status_code, 200)
            self.assertTrue(any("/plugin-ui/learnings/brain.js" in u for u in c.get("/api/plugins/ui?page=brain").json()["js"]))
            self.assertEqual(c.get("/plugin-ui/learnings/services.py").status_code, 404)      # only its ui/*.js|css
            self.assertEqual(c.get("/plugin-ui/learnings/uicheck.json").status_code, 404)
            self.assertEqual(c.get("/api/plugins/ui?page=nope").json(), {"css": [], "js": []})
        with TestClient(self._app(_w("features:\n  learnings: false\n"))) as c:
            d = c.get("/api/plugins/ui?page=index").json()
            self.assertFalse(any("/learnings/" in u for u in d["js"] + d["css"]))
            self.assertEqual(c.get("/plugin-ui/learnings/index.js").status_code, 404)

    def test_settings_defaults_and_services_come_from_the_plugin(self):
        from agentickit import config_file as C, settings_schema as ss, ext
        self.assertEqual(C.DEFAULTS["brain"]["learnings_gate"], "verify")
        paths = [f["path"] for f in ss.FIELDS]
        self.assertIn("brain.learnings_gate", paths); self.assertIn("librarian.dream", paths)
        self.assertLess(paths.index("librarian.dream"), paths.index("librarian.dream_every_days"))
        w = _w()
        self.assertEqual(ext.call("brain.parse_learnings", w, "x\nLEARNING: pin uvicorn\n"), ["pin uvicorn"])
        self.assertEqual(ext.call("brain.learnings_pending", w), 0)
        off = _w("features:\n  learnings: false\n")
        self.assertEqual(ext.call("brain.parse_learnings", off, "LEARNING: x", default=[]), [])


class BriefOrder(unittest.TestCase):
    def test_sections_keep_the_old_order(self):
        """specs, then an older decision, then learnings — as before the plugins (a stable prompt prefix)."""
        from agentickit import ext
        order = [fn.__name__ for _fid, fn in sorted(ext._load()["brief"], key=lambda x: getattr(x[1], "order", 50))]
        want = ["_spec", "_recall", "_brief", "_docs_brief", "_lens_brief"]   # v0.72 docs, v0.73.10 lenses last
        self.assertEqual(order, [n for n in want if n in order] if len(order) < len(want) else want)   # v0.84.1 smaller builds
        self.assertTrue({"_brief", "_docs_brief"} <= set(order))


if __name__ == "__main__":
    unittest.main()
