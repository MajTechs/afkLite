"""v0.37: the brain streams in newest-first; every page adapts from 375 px phones to 2560 px+ screens."""
import os
import tempfile
import time
import unittest
from pathlib import Path

from agentickit import brainlive
from _support import pages   # v0.84.1 the share build has no reactor.html

D = Path(__file__).resolve().parents[2] / "src" / "agentickit" / "dashboard"


class BrainNewestFirst(unittest.TestCase):
    def test_nodes_carry_mtime_newest_first(self):
        w = Path(tempfile.mkdtemp()); b = w / ".brain" / "wiki"; b.mkdir(parents=True)
        now = int(time.time())
        for i, name in enumerate(["old", "mid", "new"]):
            p = b / f"{name}.md"; p.write_text(f"# {name}\n[[wiki/old]] [[wiki/mid]] [[wiki/new]]\n", encoding="utf-8")
            os.utime(p, (now - 1000 + i * 100, now - 1000 + i * 100))
        brainlive._graph_cache.clear()
        g = brainlive.graph(w, max_nodes=10)
        self.assertEqual([n["id"] for n in g["nodes"]], ["wiki/new.md", "wiki/mid.md", "wiki/old.md"])
        self.assertTrue(all(n["m"] > 0 for n in g["nodes"]))


class Pages(unittest.TestCase):
    def test_stream_in_and_cache(self):
        w = (D / "web3d.js").read_text(encoding="utf-8")
        self.assertIn("n.born", w); self.assertIn("qmax", w)                       # notes fade in, links grow
        self.assertIn("cv.clientWidth / r.width", w)                                # pointer right under html zoom
        b = (D / "brain.html").read_text(encoding="utf-8")
        self.assertIn("cachedGraph(); pollGraph().then(() => Promise.all([pollBrain(), pollLive()]))", b)   # v0.56.4: cached web first, then the fresh graph, then the panels
        self.assertIn("af-brain-mini", (D / "index.html").read_text(encoding="utf-8"))

    def test_breakpoints(self):
        for f in pages("index.html", "reactor.html", "brain.html"):
            t = (D / f).read_text(encoding="utf-8")
            self.assertIn("@media (min-width: 2200px) { html { zoom: 1.25; } }", t, f)
            self.assertIn("@media (max-width: 767px)", t, f)
        i = (D / "index.html").read_text(encoding="utf-8")
        self.assertIn("if (isPhone()) setView('calm', true)", i)                   # phones get the calm view, not saved
        self.assertIn("repeat(auto-fit, minmax(150px, 1fr))", i)


if __name__ == "__main__":
    unittest.main()
