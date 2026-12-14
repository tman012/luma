"""The calendar in a real browser. run_luma_mock.py seeds an episode for every day of this week."""
import pytest

from conftest import BASE, PIN, USER

pytestmark = pytest.mark.e2e


def _open(browser, width, height):
    ctx = browser.new_context(viewport={"width": width, "height": height}, is_mobile=True, has_touch=True,
                              service_workers="block")
    pg = ctx.new_page()
    assert pg.request.post(f"{BASE}/api/auth/login", data={"name": USER, "pin": PIN}).ok
    pg.goto(f"{BASE}/settings/tv?view=calendar")
    return pg


def test_phone_shows_todays_episode(browser):
    pg = _open(browser, 390, 844)
    try:
        day = pg.wait_for_selector("[data-testid=tv-cal-phone]")
        assert "Breaking Bad" in day.inner_text()
    finally:
        pg.context.close()
