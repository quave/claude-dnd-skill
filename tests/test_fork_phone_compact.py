"""The compact phone action area keeps the story feed's spacing.

WHY
===
Fork feature (`<style id="phone-compact">`): on the phone's Move tab the idle
"Your move" hint is not shown and the sections sit 4px apart, so the story
feed gets the room. Upstream's feed (#116) places its "New" pill with margins
worked out for a 9px gap, and measures the layout from the turn status. So
that upstream's test runs unmodified and the layout stays right:

  * the idle hint is collapsed (no height, not seen, not announced) but keeps
    its place in the column, instead of `display: none`;
  * neither it nor the pill takes any room: the next section starts exactly
    one gap below the feed, with and without the pill showing. (With the
    pill's 9px margins and the 4px gap, the pill pulled the sections 5px up
    and the empty queue's extra gap pushed them 4px back: 1px off.)

Rendered by the real app in headless Chrome, with upstream's phone-feed
harness. Skips cleanly without Chrome.
"""
from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import test_phone_story_feed as feed  # noqa: E402
from chrome_harness import CHROME, untried_on_windows  # noqa: E402

#: The feed's bottom, where the first section with a height after the turn
#: status starts (its margin box), the gap between Move's sections, and the
#: turn status's height and visibility.
_LAYOUT = r"""(() => {
  const $ = id => document.getElementById(id);
  const st = $('phone-status');
  let box = st.nextElementSibling;
  while (box && !box.getBoundingClientRect().height) box = box.nextElementSibling;
  return { feed: $('text-scroll').getBoundingClientRect().bottom,
           box: box.getBoundingClientRect().top - parseFloat(getComputedStyle(box).marginTop),
           gap: parseFloat(getComputedStyle($('input-body')).rowGap),
           status: st.getBoundingClientRect().height, state: st.dataset.state || '',
           seen: getComputedStyle(st).visibility !== 'hidden' && st.getBoundingClientRect().height > 0 };
})()"""


@unittest.skipUnless(CHROME and feed.HAVE_FLASK, "needs Chrome (set CHROME_BIN) and flask")
@untried_on_windows
class PhoneCompactTest(unittest.TestCase):
    setUpClass = classmethod(feed.PhoneStoryFeedTest.setUpClass.__func__)
    tearDownClass = classmethod(feed.PhoneStoryFeedTest.tearDownClass.__func__)
    setUp = feed.PhoneStoryFeedTest.setUp
    visit = feed.PhoneStoryFeedTest.visit
    scroll_back = feed.PhoneStoryFeedTest.scroll_back
    narrate = feed.PhoneStoryFeedTest.narrate

    def _open(self, skin: str):
        self.app.post("/chunk", {"text": "\n\n".join(feed._PARAGRAPHS)})
        page = self.visit("?char=Tester", feed.PHONE, {"dnd-skin": skin})
        page.wait_for("document.querySelectorAll('#text-content .dm-block').length > 0")
        page.wait_for("document.getElementById('phone-status').dataset.state === 'compose'")
        return page

    def test_the_idle_hint_is_not_shown_and_takes_no_room(self):
        for skin in ("vellum", "editorial"):
            with self.subTest(skin=skin):
                page = self._open(skin)
                at = page.wait_for(feed._AFTER_FRAME % _LAYOUT)
                self.assertFalse(at["seen"], "the idle hint shows")
                self.assertEqual(at["status"], 0)
                self.assertAlmostEqual(at["box"] - at["feed"], at["gap"], delta=0.5,
                                       msg="the next section is not one gap below the feed")

    def test_the_new_text_pill_takes_no_room_either(self):
        for skin in ("vellum", "editorial"):
            with self.subTest(skin=skin):
                page = self._open(skin)
                self.scroll_back(page, 0)
                self.narrate(page, "Hooves on the bridge, coming fast.")
                page.wait_for(feed._PILL)
                at = page.js(_LAYOUT)
                self.assertAlmostEqual(at["box"] - at["feed"], at["gap"], delta=0.5,
                                       msg="the pill moves the next section")

    def test_a_sent_move_still_shows_its_status_line(self):
        page = self._open("vellum")
        page.js("_setPhoneStatus('sent'); true")
        at = page.wait_for(feed._AFTER_FRAME % _LAYOUT)
        self.assertEqual(at["state"], "sent")
        self.assertTrue(at["seen"], "the turn status is hidden after a move was sent")
        self.assertGreater(at["status"], 0)


if __name__ == "__main__":
    unittest.main()
