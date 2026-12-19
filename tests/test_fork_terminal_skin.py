"""The Terminal skin: a third style with its own three-panel layout.

WHY
===
Fork feature (docs/pale-tithe/terminal-skin.md). Upstream's desktop-layout
tests hold "every skin" in `window._SKINS` to one geometry: a corner clock, a
party sidebar, a reading column of one width between them. Terminal replaces
all three with a file tree, an open file and a log with a prompt, so that
geometry does not apply to it. It is therefore registered beside upstream's
list (`window._SKINS_OWN_LAYOUT`), and offered in the same Style menu.

What this file checks instead, in a real browser:

  * the desktop Style menu offers Terminal, the phone's does not, and a phone
    with Terminal stored shows vellum;
  * choosing it builds the three panels, with nothing scrolling sideways;
  * the newest narration is on screen, and stays so to the end of a block
    typed while the page is open, play button included. The button's line
    is added after the last character scrolled into view, and ended a few
    pixels under the log's edge.

Skips cleanly without Chrome (set CHROME_BIN).
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_desktop_layout as desk  # noqa: E402
from chrome_harness import CHROME  # noqa: E402

_OPTIONS = "(s => s ? [...s.options].map(o => o.value) : null)(document.getElementById(%s))"

_PANELS = r"""(() => {
  const box = id => { const el = document.getElementById(id); if (!el) return null;
    const b = el.getBoundingClientRect(); return {l: b.left, r: b.right, t: b.top, b: b.bottom, w: b.width, h: b.height}; };
  return { skin: document.documentElement.getAttribute('data-skin'),
           tree: box('term-tree'), view: box('term-view'), right: box('term-right'), log: box('text-scroll'),
           vw: innerWidth, vh: innerHeight,
           scrollW: Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) };
})()"""

_NEWEST = r"""(() => {
  const box = el => { const b = el.getBoundingClientRect(); return {t: b.top, b: b.bottom}; };
  const blocks = document.querySelectorAll('#text-content .dm-block');
  const block = blocks[blocks.length - 1];
  const bar = block.querySelector('.tts-bar');
  return { block: box(block), bar: bar ? box(bar) : null, text: block.textContent,
           log: box(document.getElementById('text-scroll')) };
})()"""


@unittest.skipUnless(CHROME, "needs Chrome or Chromium (set CHROME_BIN)")
class TerminalSkinTests(desk._BrowserTest):

    def test_upstreams_skin_list_is_upstreams_and_the_menu_adds_terminal(self):
        p = self.view(1440, 900, fresh=True)
        self.assertEqual(p["skins"], ["vellum", "editorial"])
        self.assertEqual(self.page.js(_OPTIONS % json.dumps("skin-select")),
                         ["vellum", "editorial", "terminal"])

    def test_the_phone_does_not_offer_it_and_shows_vellum_instead(self):
        self.view(390, 844, "terminal", query="?char=Aldric", mobile=True, fresh=True)
        self.assertEqual(self.page.js(_OPTIONS % json.dumps("ph-skin-select")), ["vellum", "editorial"])
        self.assertIsNone(self.page.js("document.documentElement.getAttribute('data-skin')"))
        self.assertIsNone(self.page.js("document.getElementById('term-root')"))
        self.assertEqual(self.page.js("localStorage.getItem('dnd-skin')"), "terminal",
                         "the desktop's choice was overwritten from the phone view")

    def test_choosing_it_builds_three_panels_side_by_side(self):
        for size in ((1440, 900), (1920, 1080), (1280, 800)):
            with self.subTest(size=size):
                self.view(*size, "terminal", fresh=True)
                p = self.page.js(_PANELS)
                self.assertEqual(p["skin"], "terminal")
                tree, view, right = p["tree"], p["view"], p["right"]
                for name, box in (("tree", tree), ("view", view), ("right", right)):
                    self.assertTrue(box and box["w"] > 100 and box["h"] > 300, f"the {name} panel is missing")
                self.assertLessEqual(tree["r"], view["l"] + 1)
                self.assertLessEqual(view["r"], right["l"] + 1)
                self.assertLessEqual(right["r"], p["vw"] + 1)
                self.assertLessEqual(p["scrollW"], p["vw"], "the page scrolls sideways")
                log = p["log"]
                self.assertTrue(right["l"] <= log["l"] and log["r"] <= right["r"] + 1,
                                "the log is not inside the right panel")

    def test_its_own_settings_file_lists_every_style(self):
        self.view(1440, 900, "terminal", fresh=True)
        self.assertEqual(self.page.js("window._allSkins().map(s => s.id)"),
                         ["vellum", "editorial", "terminal"])

    def test_live_narration_ends_on_screen_play_button_included(self):
        client = self.app.m.app.test_client()
        # Type Speed: Normal -> Fast -> Instant, so the test doesn't wait on typing.
        self.view(1440, 900, "terminal", click=("speed-row", "speed-row"), fresh=True)
        self.assertEqual(client.post("/chunk", json={"text": desk.LIVE_TEXT + " (t)"}).status_code, 204)
        self.assertTrue(self.page.js(desk._LIVE_DONE_JS.replace(
            "LIVE_LAST", json.dumps(desk.LIVE_LAST + " (t)"))), "the live block never finished")
        self.page.js("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))")
        p = self.page.js(_NEWEST)
        self.assertIn(desk.LIVE_LAST + " (t)", p["text"])
        self.assertGreaterEqual(p["block"]["t"], p["log"]["t"], "the newest block is off the top")
        self.assertLessEqual(p["block"]["b"], p["log"]["b"] + 0.5,
                             "the newest block ends below the visible log")
        if p["bar"]:
            self.assertLessEqual(p["bar"]["b"], p["log"]["b"] + 0.5, "the play button is cut off")


if __name__ == "__main__":
    unittest.main()
