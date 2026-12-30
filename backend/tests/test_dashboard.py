"""The dashboard in a real browser, against the real backend and media server."""

import os
import re
import shutil
import threading
import time

import pytest
from conftest import PASSWORD
from playwright.sync_api import expect, sync_playwright
from test_media import ROOT, make_sample, rig, until  # noqa: F401

CHROME = shutil.which("google-chrome") or shutil.which("chromium")

pytestmark = [
    pytest.mark.media,
    pytest.mark.skipif("GODSEYE_SKIP_MEDIA_TESTS" in os.environ, reason="skipped on request"),
]


@pytest.fixture
def ui(rig, tmp_path):  # noqa: F811
    assert (ROOT / "web/out/index.html").exists(), "Build the dashboard: cd web && npm run build"
    assert CHROME, "Chrome or Chromium is missing"
    make_sample(tmp_path)
    halt = threading.Event()

    def supervise():
        from godseye.core.db import new_session

        while not halt.wait(0.5):
            with new_session() as db:
                rig.supervisor.tick(db)

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        thread = threading.Thread(target=supervise)
        thread.start()

        class Ui:
            base = f"http://127.0.0.1:{rig.api}"
            shots = os.environ.get("GODSEYE_SCREENSHOTS")
            problems: list[str] = []

            def open(self, width=1360, height=850):
                page = browser.new_page(viewport={"width": width, "height": height})
                page.set_default_timeout(15000)
                page.on("pageerror", lambda e: self.problems.append(str(e)))
                page.on(
                    "console",
                    lambda m: (
                        self.problems.append(m.text)
                        if "Content Security Policy" in m.text or "Hydration" in m.text
                        else None
                    ),
                )
                return page

            def sign_in(self, page, key):
                page.goto(f"{self.base}/")
                page.get_by_label("Email").fill(f"{key}@example.test")
                page.get_by_label("Password").fill(PASSWORD)
                page.get_by_role("button", name="Sign in").click()
                expect(page.get_by_role("navigation", name="Main")).to_be_visible()

            def shot(self, page, name):
                if self.shots:
                    page.screenshot(path=f"{self.shots}/{name}.png")

        ui = Ui()
        ui.rig = rig
        ui.problems = []
        try:
            yield ui
        finally:
            halt.set()
            thread.join()
            browser.close()
    assert ui.problems == []


def playing(page):
    """True when the picture is really moving, not just present."""

    def frames():
        return page.evaluate(
            "() => document.querySelector('video')?.getVideoPlaybackQuality().totalVideoFrames ?? 0"
        )

    # Polled from here: the page's security policy rightly blocks wait_for_function.
    until(lambda: frames() > 0, 20)
    before = frames()
    return until(lambda: frames() > before + 5, 8)


def test_admin_sets_up_a_site_and_watches_a_camera(ui):
    page = ui.open()
    page.goto(f"{ui.base}/cameras/")
    page.get_by_label("Email").fill("org_admin@example.test")
    page.get_by_label("Password").fill("wrong")
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("alert").filter(has_text="Incorrect email or password")).to_be_visible()
    ui.shot(page, "sign-in")
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("heading", name="Cameras")).to_be_visible()  # back where we were going

    page.get_by_role("link", name="Sites").click()
    page.get_by_role("link", name="Add site").click()
    page.get_by_label("Name").fill("Home")
    page.get_by_role("button", name="Add site").click()
    page.get_by_role("link", name="Change networks").click()
    page.get_by_label("Networks").fill("10.0.0.0/8")
    page.get_by_label("Why these are allowed").fill("Our own camera network")
    page.get_by_role("button", name="Save networks").click()
    expect(page.get_by_text("network is too large")).to_be_visible()
    page.get_by_label("Networks").fill("192.168.1.0/24")
    page.get_by_role("button", name="Save networks").click()
    expect(page.get_by_text("192.168.1.0/24")).to_be_visible()

    page.get_by_role("link", name="Cameras").click()
    page.get_by_role("link", name="Add camera").click()
    page.get_by_label("Name", exact=True).fill("Front gate")
    page.get_by_label("Site").select_option(label="Home")
    page.get_by_label("IP address").fill("10.1.2.3")
    page.get_by_role("button", name="Add camera").click()
    expect(page.get_by_text("not in a network authorized")).to_be_visible()
    ui.shot(page, "add-camera")
    page.get_by_label("How it connects").select_option("file")
    page.get_by_label("File name").fill("sample.mp4")
    page.get_by_role("button", name="Add camera").click()

    expect(page.get_by_role("heading", name="Front gate")).to_be_visible()
    assert playing(page)
    expect(page.locator(".live")).to_have_text("Live")
    ui.shot(page, "camera")

    page.get_by_role("link", name="Overview").click()
    expect(page.get_by_role("heading", name="1 camera online")).to_be_visible()
    ui.shot(page, "overview")
    page.get_by_role("link", name="Live", exact=True).click()
    assert playing(page)
    ui.shot(page, "live")

    page.get_by_role("link", name="Front gate").click()
    page.get_by_role("link", name="Edit camera").click()
    page.get_by_role("link", name="Retire this camera").click()
    page.get_by_role("button", name="Retire camera").click()
    expect(page.get_by_text("No cameras yet")).to_be_visible()


def test_people_and_roles(ui):
    page = ui.open()
    ui.sign_in(page, "org_admin")
    page.get_by_role("link", name="People").click()
    page.get_by_role("link", name="Add person").click()
    page.get_by_label("Email").fill("guard@example.test")
    page.get_by_label("Name", exact=True).fill("Night guard")
    page.get_by_label("Role").select_option("operator")
    page.get_by_role("checkbox", name="Main").check()
    page.get_by_label("First password").fill(PASSWORD)
    page.get_by_role("button", name="Add person").click()
    expect(page.get_by_role("link", name="Night guard")).to_be_visible()
    ui.shot(page, "people")

    guard = ui.open()
    ui.sign_in(guard, "guard")
    menu = guard.get_by_role("navigation", name="Main").get_by_role("listitem")
    expect(menu).to_have_text(["Overview", "Live", "Cameras", "Sites"])

    page.get_by_role("link", name="Night guard").click()
    page.get_by_label("Can sign in").uncheck()
    page.get_by_role("button", name="Save changes").click()
    expect(page.get_by_role("row", name=re.compile("Night guard"))).to_contain_text("Suspended")
    guard.reload()
    expect(guard.get_by_role("button", name="Sign in")).to_be_visible()

    auditor = ui.open()
    ui.sign_in(auditor, "auditor")
    menu = auditor.get_by_role("navigation", name="Main").get_by_role("listitem")
    expect(menu).to_have_text(["Overview", "Cameras", "Sites", "Activity log"])
    auditor.get_by_role("link", name="Activity log").click()
    expect(auditor.get_by_role("cell", name="Changed a person")).to_be_visible()
    ui.shot(auditor, "activity")


def test_sign_in_cannot_redirect_elsewhere(ui):
    page = ui.open()
    page.goto(f"{ui.base}/sign-in/?next=//evil.example/x")
    page.get_by_label("Email").fill("viewer@example.test")
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("navigation", name="Main")).to_be_visible()
    assert page.url == f"{ui.base}/"


def test_hls_takes_over_and_outlives_its_token(ui):
    from sqlalchemy import func, select

    from godseye.core.config import get_settings
    from godseye.streams.models import PlaybackSession

    get_settings().playback_token_seconds = 8
    camera = ui.rig.add({"type": "file", "filename": "sample.mp4"})
    page = ui.open(420, 800)
    page.add_init_script("window.RTCPeerConnection = class { constructor() { throw Error('no') } }")
    ui.sign_in(page, "viewer")
    page.goto(f"{ui.base}/live/camera/?id={camera}")
    assert playing(page)
    expect(page.locator(".live")).to_contain_text("a few seconds behind")
    time.sleep(10)  # longer than a token lasts in this test
    assert playing(page)
    ui.shot(page, "phone")
    page.goto(f"{ui.base}/live/")
    ui.shot(page, "phone-live")
    ui.rig.world.db.expire_all()
    assert ui.rig.world.db.scalar(select(func.count()).select_from(PlaybackSession)) <= 3
