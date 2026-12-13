"""Calendar cards are exactly their text: no reserved image box, and columns start at their content height. jsdom has
no layout, so only a browser can see a gap. run_luma_mock.py seeds an episode for every day of this week."""
import os

import pytest

from conftest import BASE, PIN, SHOTS, USER

pytestmark = pytest.mark.e2e

MEASURE = r"""() => {
  const px = v => parseFloat(v) || 0;
  const edges = cs => px(cs.paddingTop) + px(cs.paddingBottom) + px(cs.borderTopWidth) + px(cs.borderBottomWidth);
  return [...document.querySelectorAll('[data-testid=tv-cal-grid] [data-testid=tv-agenda-row]')].map(card => {
    const text = card.querySelector('.tvc-text');
    const cs = getComputedStyle(text);
    const lines = [...text.children].map(k => k.getBoundingClientRect().height);
    const content = lines.reduce((a, b) => a + b, 0) + Math.max(0, lines.length - 1) * px(cs.rowGap)
      + edges(cs) + edges(getComputedStyle(card));
    return { h: card.getBoundingClientRect().height, content, media: card.querySelectorAll('img,picture,video').length };
  });
}"""


def _open(browser, width, height, phone):
    ctx = browser.new_context(viewport={"width": width, "height": height}, is_mobile=phone, has_touch=phone,
                              service_workers="block")
    pg = ctx.new_page()
    assert pg.request.post(f"{BASE}/api/auth/login", data={"name": USER, "pin": PIN}).ok
    pg.goto(f"{BASE}/settings/tv?view=calendar")
    return pg


@pytest.mark.parametrize("width", [1440, 1100, 768])
def test_week_grid_cards_are_their_text(browser, width):
    pg = _open(browser, width, 900, False)
    try:
        pg.wait_for_selector("[data-testid=tv-agenda-row]")
        pg.wait_for_timeout(800)                                  # the week fades and rises in
        pg.screenshot(path=os.path.join(SHOTS, f"tv-calendar-{width}.png"))
        cards = pg.evaluate(MEASURE)
        assert len(cards) == 7
        for c in cards:
            assert c["media"] == 0 and abs(c["h"] - c["content"]) <= 1.5, c
        assert pg.evaluate("() => getComputedStyle(document.querySelector('[data-testid=tv-cal-grid]')).alignItems") == "start"
    finally:
        pg.context.close()


def test_phone_shows_todays_episode(browser):
    pg = _open(browser, 390, 844, True)
    try:
        day = pg.wait_for_selector("[data-testid=tv-cal-phone]")
        assert "Breaking Bad" in day.inner_text()
    finally:
        pg.context.close()
