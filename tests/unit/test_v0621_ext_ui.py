"""v0.62.1 core: the dashboard's plugin loader works with no plugins at all, and core settings never point at one."""
from __future__ import annotations

import unittest
from pathlib import Path
from _support import pages   # v0.84.1 the share build has no reactor.html

D = Path(__file__).resolve().parents[2] / "src" / "agentickit" / "dashboard"


class Shell(unittest.TestCase):
    def test_every_page_loads_ext_first_and_whoami_is_gone(self):
        for page in pages("index.html", "brain.html", "reactor.html"):
            s = (D / page).read_text(encoding="utf-8")
            self.assertIn('/static/ext.js', s, page)
            self.assertNotIn("whoami.js", s, page)
            self.assertIn(f'data-page="{page[:-5]}"', s)
        self.assertFalse((D / "whoami.js").exists())
        js = (D / "ext.js").read_text(encoding="utf-8")
        for k in ("AFK.on", "AFK.emit", "AFK.html", "AFK.first", "AFK.ready", "window.AFKID"):
            self.assertIn(k, js)

    def test_plugin_assets_need_a_known_page_and_an_on_plugin(self):
        from agentickit import plugins as P
        st = {"x": {"on": False}}
        self.assertEqual(P.ui_assets(st, "index"), {"css": [], "js": []})
        self.assertIsNone(P.ui_file(st, "x", "index.js"))
        self.assertIsNone(P.ui_file({"x": {"on": True}}, "x", "../services.py"))
        self.assertEqual(P.ui_assets({}, "nope"), {"css": [], "js": []})


if __name__ == "__main__":
    unittest.main()
