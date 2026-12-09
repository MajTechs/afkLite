"""v0.64.1: one header on every page — afkbar.css / afkbar.js, no per-width header rules left behind."""
import re
import unittest
from pathlib import Path
from _support import pages   # v0.84.1 the share build has no reactor.html

D = Path(__file__).resolve().parents[2] / "src" / "agentickit" / "dashboard"


class SharedHeader(unittest.TestCase):
    def test_every_page_uses_the_bar(self):
        for f in pages("index.html", "brain.html", "reactor.html"):
            t = (D / f).read_text(encoding="utf-8")
            self.assertRegex(t, r'<header class="[^"]*\bafkbar', f); self.assertIn("/static/afkbar.css", t, f); self.assertIn("/static/afkbar.js", t, f)
            nav = re.search(r'<nav class="afk-nav[^"]*"[^>]*>(.*?)</nav>', t, re.S).group(1)
            # v0.84.1 the reactor plugin adds its own link (tests/unit/plugins/test_plug_reactor_page.py)
            self.assertEqual([h for h in re.findall(r'href="([^"]+)"', nav) if h in ("/", "/brain")], ["/", "/brain"], f)
            self.assertIn('data-p="', t, f)

    def test_old_header_rules_are_gone(self):
        t = (D / "index.html").read_text(encoding="utf-8")
        css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", t, re.S))
        for old in (".d1top", ".topbar", ".d1nav {", "#view-switch { position: absolute"):
            self.assertNotIn(old, css, old)
        r = (D / "reactor.html").read_text(encoding="utf-8") if (D / "reactor.html").exists() else ""
        self.assertNotIn("header .hv.opt", r); self.assertNotIn("#b-voice, #b-sound", r)

    def test_bar_script_contract(self):
        js = (D / "afkbar.js").read_text(encoding="utf-8")
        for k in ("data-afk-off", "afk-menu", "btn-settings", "/#settings", "ResizeObserver", "MutationObserver"):
            self.assertIn(k, js)
        self.assertIn("location.hash === '#settings'", (D / "index.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()


class Kit(unittest.TestCase):
    """v0.65: kit.css loads last and sets the one shape; no page re-pills its buttons."""
    def test_kit_loaded_after_the_page_style(self):
        for f in pages("index.html", "brain.html", "reactor.html"):
            t = (D / f).read_text(encoding="utf-8")
            self.assertIn("/static/kit.css", t, f)
            self.assertGreater(t.index("/static/kit.css"), t.rindex("</style>", 0, t.index("</head>")), f)

    def test_no_pill_buttons_left(self):
        for f in pages("index.html", "brain.html", "reactor.html"):
            css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", (D / f).read_text(encoding="utf-8"), re.S))
            for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
                if re.search(r"border-radius:\s*9{3,4}px", body):
                    self.assertNotRegex(sel, r"\.tb-btn|(^|[\s,])\.sm\b|(^|[\s,])\.tb\b|\.btn\b|\.back\b|(^|\s)button\b", f"{f}: {sel.strip()[:80]}")

    def test_no_tailwind_buttons_left(self):
        """v0.65.1: every button uses the kit's classes (tb-btn / sm + primary / go / ok / no / ghost), not ad-hoc utility mixes."""
        t = (D / "index.html").read_text(encoding="utf-8")
        bad = [c for c in re.findall(r'<button\b[^>]*?class="([^"]*)"', t) if re.search(r'\bpx-[\d.]+\b', c) and "rounded-full" not in c and "nh-opt" not in c]   # nh-opt: multi-line answer options (cards)
        self.assertEqual(bad, [])
        phone = D.parent / "plugins" / "remote" / "phone.html"   # the remote plugin (absent in a stripped build)
        if phone.exists():
            self.assertIn("border-radius: 10px; min-height: 40px", phone.read_text(encoding="utf-8"))

    def test_toggles_use_the_dot(self):
        self.assertIn("am.dataset.tg", (D / "index.html").read_text(encoding="utf-8"))
        if (D / "reactor.html").exists():
            self.assertIn("b.dataset.tg", (D / "reactor.html").read_text(encoding="utf-8"))
        k = (D / "kit.css").read_text(encoding="utf-8")
        for t in ('[data-tg="on"]', "--k-r: 8px", "13px"):
            self.assertIn(t, k)


class Palette(unittest.TestCase):
    """v0.65.2: ⌘K on every page; destructive actions ask twice; deep links from other pages."""
    def test_loaded_everywhere_after_the_bar(self):
        for f in pages("index.html", "brain.html", "reactor.html"):
            t = (D / f).read_text(encoding="utf-8")
            self.assertIn("/static/cmdk.js", t, f); self.assertGreater(t.index("/static/cmdk.js"), t.index("/static/afkbar.js"), f)

    def test_contract(self):
        js = (D / "cmdk.js").read_text(encoding="utf-8")
        for k in ("e.ctrlKey || e.metaKey", "press Enter again", "/#settings/", "/#ticket/", "/api/backlog", "btn-cmdk", "prefers-reduced-motion" if False else "k-tick"):
            self.assertIn(k, js)
        self.assertIn("prefers-reduced-motion", (D / "kit.css").read_text(encoding="utf-8"))


class SettingsWindow(unittest.TestCase):
    """v0.66: the Settings window — grouped cards, label / control rows, search, changed marks, a save bar."""
    def test_contract(self):
        t = (D / "index.html").read_text(encoding="utf-8")
        self.assertGreater(t.index("/static/settings.css"), t.index("/static/kit.css"))
        for k in ("function _setGroupsHtml", "function setDiscard", "function setBar", 'id="set-q"', 'id="set-bar"', 'class="sswitch"', "class=\"sdot\""):
            self.assertIn(k, t, k)
        self.assertNotIn('<button type="button" class="tb-btn primary" onclick="saveSettings()">save changes</button>\n      <button type="button" class="tb-btn icon"', t)
        css = (D / "settings.css").read_text(encoding="utf-8")
        for k in (".sv2 .srow", ".sswitch", ".sv2 .sbar", "html.light", "max-width: 760px"):
            self.assertIn(k, css, k)
