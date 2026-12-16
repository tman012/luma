"""The main ways through Luma in a real browser, phone and tablet: sign in, search and open a movie and a show, and
Settings, which is fetched as its own file. On a computer Luma is only its Settings."""
import os
import re

import pytest

from conftest import BASE, COMPUTER, PIN, SHOTS, USER, VIEWPORTS

pytestmark = pytest.mark.e2e
SETTINGS_FILE = re.compile(r"/assets/LibrariesPage-[\w-]+\.js")


@pytest.fixture(params=list(VIEWPORTS))
def page(request, browser):
    """As conftest's, without the service worker: it would fetch the files these tests hold back."""
    ctx = browser.new_context(viewport=VIEWPORTS[request.param], is_mobile=True, has_touch=True, service_workers="block")
    pg = ctx.new_page()
    assert pg.request.post(f"{BASE}/api/auth/login", data={"name": USER, "pin": PIN}).ok
    pg.viewport_name = request.param
    yield pg
    ctx.close()


@pytest.fixture
def errors(page):
    seen = []
    page.on("pageerror", lambda e: seen.append(str(e)))
    yield seen
    assert not seen


def home(page):
    page.goto(f"{BASE}/")
    page.get_by_role("button", name="Search", exact=True).first.wait_for()
    page.wait_for_function("!document.documentElement.hasAttribute('data-splash')")


def settings_is_open(page):
    page.get_by_text("iOS/Android", exact=True).first.wait_for()
    page.get_by_text("Connectors", exact=True).first.wait_for()


def test_sign_in_form_opens_home(page, errors):
    page.context.clear_cookies()
    page.goto(f"{BASE}/login")
    page.locator("input:visible").nth(0).fill(USER)
    page.locator("input[type=password]:visible").fill(PIN)
    page.get_by_role("button", name="Sign in", exact=True).click()
    page.get_by_role("button", name="Search", exact=True).first.wait_for()


@pytest.mark.parametrize("typed,title", [("Interstel", "Interstellar"), ("Breaking", "Breaking Bad")])
def test_search_opens_an_owned_title_ready_to_watch(page, errors, typed, title):
    home(page)
    page.get_by_role("button", name="Search", exact=True).first.click()
    page.locator("input[type=search]:visible").first.fill(typed)
    page.get_by_text(title, exact=True).first.click()
    page.wait_for_selector("[data-owned-watch]", state="attached")
    page.wait_for_timeout(800)
    page.screenshot(path=os.path.join(SHOTS, f"flow-{page.viewport_name}-{typed}.png"))
    watch = page.get_by_role("button", name=re.compile(r"^(Watch|Play)\b")).first
    assert watch.is_visible()
    if page.viewport_name == "phone":                  # the shared cast row, in both sheets
        page.get_by_text("Amy Example", exact=True).scroll_into_view_if_needed()
        assert page.get_by_text("Lead", exact=True).is_visible()
        page.wait_for_timeout(500)
        page.screenshot(path=os.path.join(SHOTS, f"flow-phone-{typed}-cast.png"))


def test_settings_is_not_part_of_the_start_and_arrives_on_its_own(page, errors):
    asked = []
    page.on("request", lambda r: asked.append(r.url) if SETTINGS_FILE.search(r.url) else None)
    page.goto(f"{BASE}/")                              # until everything the page itself loads is in
    assert not asked
    page.wait_for_timeout(6000)                        # fetched quietly a few seconds later
    assert len(asked) == 1


def test_settings_opened_directly_keeps_the_splash_until_it_is_there(page, errors):
    def slow(route):
        page.wait_for_timeout(1500)
        route.continue_()
    page.route(SETTINGS_FILE, slow)
    page.goto(f"{BASE}/settings", wait_until="commit")
    page.wait_for_timeout(1000)
    assert page.locator("html[data-splash]").count() == 1
    settings_is_open(page)
    page.wait_for_function("!document.documentElement.hasAttribute('data-splash')")


def test_a_tab_left_open_across_an_update_still_opens_settings(page, errors):
    """The old build's file is gone from the server: the page loads again and lands on Settings."""
    page.add_init_script("""if (!sessionStorage.getItem('luma-settings-reloaded-at')) {
        const real = window.setTimeout; window.setTimeout = (f, ms, ...a) => real(f, ms === 4000 ? 1e8 : ms, ...a); }""")
    home(page)
    gone = []

    def old_build(route):
        if gone:
            return route.continue_()
        gone.append(route.request.url)
        route.fulfill(status=404, body="")
    page.route(SETTINGS_FILE, old_build)
    open_settings(page)
    settings_is_open(page)
    assert "/settings" in page.url
    assert page.evaluate("sessionStorage.getItem('luma-settings-reloaded-at')")


def open_settings(page):
    page.get_by_role("button", name="Account", exact=True).first.click()
    page.get_by_text("Settings", exact=True).first.click()


def test_settings_from_home_and_back(page, errors):
    home(page)
    open_settings(page)
    settings_is_open(page)
    page.screenshot(path=os.path.join(SHOTS, f"flow-{page.viewport_name}-settings.png"))
    page.go_back()
    page.get_by_role("button", name="Search", exact=True).first.wait_for()


@pytest.fixture
def computer(browser):
    ctx = browser.new_context(viewport=COMPUTER, service_workers="block")
    pg = ctx.new_page()
    seen = []
    pg.on("pageerror", lambda e: seen.append(str(e)))
    yield pg
    ctx.close()
    assert not seen


def test_a_computer_signs_in_to_settings_and_gets_nothing_else(computer):
    computer.goto(f"{BASE}/login")
    computer.locator("input:visible").nth(0).fill(USER)
    computer.locator("input[type=password]:visible").fill(PIN)
    computer.get_by_role("button", name="Sign in", exact=True).click()
    nav = computer.get_by_test_id("settings-nav")
    nav.wait_for()
    assert computer.url.endswith("/settings/home-screen")
    assert not computer.get_by_role("button", name="Search", exact=True).count()
    want = ["iOS/Android", "Connectors", "Library paths", "Trackers", "TV", "Rooms"]
    # The section links render after the nav itself: wait for them, don't read the first frame.
    computer.wait_for_function(
        "want => { const t = [...document.querySelectorAll('[data-testid=settings-nav] a')].map(a => a.textContent.trim());"
        " return want.every(w => t.includes(w)); }", arg=want)
    links = nav.get_by_role("link").all_inner_texts()
    assert set(want) <= set(links)
    for name in links:
        nav.get_by_role("link", name=name, exact=True).click()
        computer.get_by_test_id("settings-main").get_by_role("heading", name=name, exact=True).first.wait_for()
        computer.wait_for_timeout(700)
        computer.screenshot(path=os.path.join(SHOTS, f"computer-{name.lower().replace(' ', '-').replace('/', '-')}.png"))
        assert computer.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_a_computer_opens_settings_from_a_phone_address(computer):
    assert computer.request.post(f"{BASE}/api/auth/login", data={"name": USER, "pin": PIN}).ok
    for path, lands in (("/", "/settings/home-screen"), ("/settings/tv?view=calendar", "/settings/tv?view=calendar")):
        computer.goto(BASE + path)
        computer.get_by_test_id("settings-nav").wait_for()
        computer.wait_for_url(BASE + lands)
        computer.wait_for_function("!document.documentElement.hasAttribute('data-splash')")
        assert computer.locator("#splash").count() == 0
