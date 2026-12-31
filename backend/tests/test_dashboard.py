"""The dashboard in a real browser, against the real backend and media server."""

import os
import re
import shutil
import subprocess
import threading
import time

import pytest
from conftest import PASSWORD
from playwright.sync_api import expect, sync_playwright
from test_media import FFMPEG, ROOT, make_sample, rig, until  # noqa: F401

from godseye.cameras.models import Camera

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


def test_a_camera_that_webrtc_cannot_carry(ui, tmp_path):
    """Video with B-frames, as some cameras send. It must still play, over HLS."""
    subprocess.run(
        f"{FFMPEG} -loglevel error -f lavfi -i testsrc2=size=320x240:rate=10 -t 10 -g 20 "
        f"-c:v libx264 -preset veryfast -bf 3 -pix_fmt yuv420p {tmp_path}/b.mp4".split(),
        check=True,
    )
    ui.rig.add({"type": "file", "filename": "b.mp4"})
    page = ui.open()
    ui.sign_in(page, "org_admin")
    page.goto(f"{ui.base}/live/")
    expect(page.locator(".live")).to_have_text("Live, a few seconds behind", timeout=40000)
    assert playing(page)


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
    expect(menu).to_have_text(
        [
            "Overview",
            "Live",
            "Recordings",
            "Map",
            "Alerts",
            "Incidents",
            "God's Eye",
            "Vehicles",
            "Cameras",
            "Sites",
        ]
    )

    page.get_by_role("link", name="Night guard").click()
    page.get_by_label("Can sign in").uncheck()
    page.get_by_role("button", name="Save changes").click()
    expect(page.get_by_role("row", name=re.compile("Night guard"))).to_contain_text("Suspended")
    guard.reload()
    expect(guard.get_by_role("button", name="Sign in")).to_be_visible()

    auditor = ui.open()
    ui.sign_in(auditor, "auditor")
    menu = auditor.get_by_role("navigation", name="Main").get_by_role("listitem")
    expect(menu).to_have_text(["Overview", "Map", "Cameras", "Sites", "Activity log"])
    auditor.get_by_role("link", name="Activity log").click()
    expect(auditor.get_by_role("cell", name="Changed a person")).to_be_visible()
    ui.shot(auditor, "activity")


def test_following_a_person(ui):
    cv2 = pytest.importorskip("cv2", reason="needs the 'vision' extra")
    import numpy as np
    from test_people import look, see

    from godseye.cameras.models import Camera
    from godseye.people.models import LiveBoxes, Sighting

    world = ui.rig.world
    admin = ui.open()
    ui.sign_in(admin, "org_admin")
    admin.get_by_role("link", name="God's Eye").click()
    expect(admin.get_by_text("God's Eye is off at every site.")).to_be_visible()
    admin.goto(f"{ui.base}/sites/view/?id={world.site.id}")
    admin.get_by_role("link", name="Change God's Eye").click()
    admin.get_by_label("Follow people between").check()
    admin.get_by_label("Forget people after").select_option("72")
    admin.get_by_label("Why").fill("Following intruders between the gates")
    admin.get_by_role("button", name="Save").click()
    expect(admin.get_by_text("forgotten 72 hours after")).to_be_visible()

    camera_id = ui.rig.add({"type": "file", "filename": "sample.mp4"})
    admin.goto(f"{ui.base}/cameras/edit/?id={camera_id}")
    admin.get_by_label("Find people").check()
    admin.get_by_role("button", name="Save changes").click()
    expect(admin.get_by_text("Finds people")).to_be_visible()

    world.db.expire_all()
    gate = world.db.query(Camera).one()
    yard = Camera(site=world.site, name="Back yard", source_type="file", source_ref="none.mp4")
    world.db.add(yard)
    world.db.flush()
    first, _ = see(world, gate, look(1), 12)
    see(world, yard, look(1, 0.3), 8, 1.5)
    wrong, _ = see(world, gate, look(1, 0.35), 3)
    see(world, yard, look(5), 1)
    for i, sighting in enumerate(world.db.query(Sighting).order_by(Sighting.started_at)):
        picture = np.full((256, 128, 3), (60 + 40 * i, 90, 160 - 30 * i), np.uint8)
        sighting.picture = cv2.imencode(".jpg", picture)[1].tobytes()
    world.db.commit()

    page = ui.open()
    ui.sign_in(page, "operator")
    page.get_by_role("link", name="God's Eye").click()
    expect(page.locator(".faces li")).to_have_count(2)
    ui.shot(page, "gods-eye")
    page.get_by_role("link", name="Person 1").click()
    expect(page.get_by_role("heading", name="Person 1")).to_be_visible()
    expect(page.locator(".lane a")).to_have_count(3)
    until(lambda: page.evaluate("() => document.querySelector('.sightings img')?.naturalWidth"))
    ui.shot(page, "person")
    expect(page.get_by_role("link", name="Erase this person")).to_have_count(0)

    page.locator(f"[id='{wrong.id}']").get_by_role("link", name="This is someone else").click()
    page.get_by_role("button", name="Give them a new number").click()
    expect(page.get_by_role("heading", name="Person 3")).to_be_visible()
    page.get_by_role("link", name="Find similar people").click()
    page.get_by_role("link", name="Person 1").click()
    expect(page.get_by_text("All sightings will belong to Person 1")).to_be_visible()
    ui.shot(page, "same")
    page.get_by_role("button", name="Yes, join them").click()
    expect(page.get_by_role("heading", name="Person 1")).to_be_visible()
    expect(page.locator(".sightings li")).to_have_count(3)

    # Outlines over live video lead to the person.
    stop = threading.Event()

    def keep_visible():
        from godseye.core.db import new_session, utcnow

        box = [{"box": [0.3, 0.2, 0.5, 0.9], "sighting_id": str(first.id)}]
        while not stop.wait(0.3):
            with new_session() as db:
                db.merge(LiveBoxes(camera_id=gate.id, at=utcnow(), boxes=box))
                db.commit()

    thread = threading.Thread(target=keep_visible)
    thread.start()
    try:
        page.goto(f"{ui.base}/live/camera/?id={camera_id}")
        expect(page.locator(".boxes text")).to_have_text("Person 1", timeout=30000)
        ui.shot(page, "outlines")
        page.locator(".boxes a").click()
        expect(page.get_by_role("heading", name="Person 1")).to_be_visible()
    finally:
        stop.set()
        thread.join()

    phone = ui.open(420, 850)
    ui.sign_in(phone, "org_admin")
    phone.goto(f"{ui.base}/gods-eye/person/?id={_person_id(world)}")
    expect(phone.locator(".sightings li")).to_have_count(3)
    ui.shot(phone, "person-phone")
    phone.get_by_role("link", name="Erase this person").click()
    phone.get_by_role("button", name="Erase for good").click()
    expect(phone.locator(".faces li")).to_have_count(1)


def _person_id(world):
    from godseye.people.models import Person

    world.db.expire_all()
    return world.db.query(Person).filter_by(number=1).one().id


def test_rule_to_alert_to_incident(ui):
    cv2 = pytest.importorskip("cv2", reason="needs the 'vision' extra")
    import numpy as np

    from godseye.alerts import service
    from godseye.alerts.models import Rule
    from godseye.core.db import utcnow

    camera = ui.rig.add({"type": "file", "filename": "sample.mp4"})
    page = ui.open()
    ui.sign_in(page, "site_admin")
    page.get_by_role("link", name="Alerts").click()
    expect(page.get_by_text("There are no alert rules")).to_be_visible()
    page.goto(f"{ui.base}/alerts/rules/new/?camera={camera}")
    assert playing(page)

    # Draw an area, change to a line, which starts over, and draw that.
    drawing = page.locator(".draw svg")
    box = drawing.bounding_box()

    def click(x, y):
        drawing.click(position={"x": box["width"] * x, "y": box["height"] * y})

    for corner in ((0.3, 0.3), (0.7, 0.3), (0.6, 0.8)):
        click(*corner)
    expect(page.locator(".corners li")).to_have_count(3)
    page.get_by_label("Raise an alert when").select_option("line")
    expect(page.locator(".corners li")).to_have_count(0)
    click(0.5, 0.25)
    click(0.5, 0.75)
    page.get_by_label("Direction").select_option("right")
    page.get_by_label("Point 2, percent from the top").fill("80")
    page.get_by_label("Name").fill("Over the fence")
    page.get_by_label("How serious").select_option("high")
    page.get_by_label("All day").uncheck()
    ui.shot(page, "rule")
    page.get_by_role("button", name="Add rule").click()
    expect(page.get_by_text("crosses the line in the marked direction")).to_be_visible()
    expect(page.get_by_text("from 22:00 to 06:00")).to_be_visible()
    expect(page.get_by_text("not looking for people")).to_be_visible()
    ui.shot(page, "rules")

    db = ui.rig.world.db
    db.expire_all()
    rule = db.query(Rule).one()
    [start, end] = rule.points
    # The picture is 4:3 inside a 16:9 frame, so the middle stays the middle.
    assert start == pytest.approx([0.5, 0.25], abs=0.01) and end == [start[0], 0.8]
    page.get_by_role("link", name="Over the fence").click()
    expect(page.locator(".corners li")).to_have_count(2)
    page.get_by_role("button", name="Save changes").click()
    expect(page.get_by_role("heading", name="Alert rules for Synthetic")).to_be_visible()
    db.expire_all()
    assert rule.points == [start, end] and rule.starts.hour == 22

    picture = cv2.imencode(".jpg", np.full((240, 320, 3), (90, 120, 60), np.uint8))[1].tobytes()
    for _ in range(3):
        service.raise_alert(db, rule.id, utcnow(), picture=lambda: picture)
    db.commit()

    guard = ui.open()
    ui.sign_in(guard, "operator")
    menu = guard.get_by_role("navigation", name="Main")
    expect(menu.locator(".count")).to_have_text("1 new")
    menu.get_by_role("link", name="Alerts").click()
    expect(guard.get_by_text("Happened 3 times")).to_be_visible()
    ui.shot(guard, "alerts")
    guard.get_by_role("link", name="Over the fence").click()
    expect(guard.get_by_text("Nobody is looking at it yet")).to_be_visible()
    until(lambda: guard.evaluate("() => document.querySelector('.still img')?.naturalWidth"))
    ui.shot(guard, "alert")
    guard.get_by_role("button", name="I am looking at it").click()
    expect(guard.get_by_text("operator is looking at it")).to_be_visible()
    expect(menu.locator(".count")).to_have_count(0)
    guard.get_by_role("link", name="Make it an incident").click()
    guard.get_by_role("link", name="Open a new incident").click()
    guard.get_by_label("What happened").fill("Someone climbed the fence")
    guard.get_by_role("button", name="Open incident").click()
    expect(guard.get_by_role("heading", name="Incident 1")).to_be_visible()
    guard.get_by_label("Note").fill("Sent the patrol")
    guard.get_by_role("button", name="Add note").click()
    expect(guard.locator(".story")).to_contain_text("Sent the patrol")
    expect(guard.get_by_label("Note")).to_have_value("")
    ui.shot(guard, "incident")

    service.raise_alert(db, rule.id, utcnow())
    db.commit()
    guard.goto(f"{ui.base}/alerts/")
    guard.get_by_role("link", name="Over the fence").click()
    guard.get_by_role("link", name="Make it an incident").click()
    guard.get_by_label("Someone climbed the fence").check()
    guard.get_by_role("button", name="Add to this incident").click()
    expect(guard.locator(".alerts li")).to_have_count(2)
    guard.get_by_role("link", name="Close incident").click()
    guard.get_by_label("How it ended").fill("It was the gardener")
    guard.get_by_role("button", name="Close incident").click()
    expect(guard.get_by_role("button", name="Open again")).to_be_visible()

    service.raise_alert(db, rule.id, utcnow())
    db.commit()
    guard.goto(f"{ui.base}/alerts/")
    guard.get_by_role("link", name="Over the fence").click()
    guard.get_by_role("link", name="Close alert").click()
    guard.get_by_label("A false alarm").check()
    guard.get_by_role("button", name="Close alert").click()
    expect(guard.get_by_text("Nothing needs attention.")).to_be_visible()
    page.goto(f"{ui.base}/alerts/rules/")
    expect(page.get_by_text("3 alerts, 1 false")).to_be_visible()
    phone = ui.open(420, 850)
    ui.sign_in(phone, "operator")
    phone.goto(f"{ui.base}/alerts/?state=closed")
    expect(phone.locator(".alerts li")).to_have_count(3)
    ui.shot(phone, "alerts-phone")


def test_map(ui, tmp_path):
    cv2 = pytest.importorskip("cv2", reason="needs the 'vision' extra")
    import numpy as np

    from godseye.alerts import service
    from godseye.alerts.models import Rule
    from godseye.cameras.models import Camera
    from godseye.core.db import utcnow

    ui.rig.add({"type": "file", "filename": "sample.mp4"})
    drawing = np.full((600, 900, 3), 255, np.uint8)
    cv2.rectangle(drawing, (60, 60), (840, 540), (90, 90, 90), 6)
    cv2.line(drawing, (450, 60), (450, 540), (90, 90, 90), 6)
    cv2.imwrite(str(tmp_path / "plan.png"), drawing)
    page = ui.open()
    ui.sign_in(page, "org_admin")
    page.get_by_role("link", name="Map").click()
    page.get_by_role("link", name="Add a map").click()
    page.get_by_label("Site").select_option(label="Main")
    page.get_by_label("Name").fill("Ground floor")
    page.get_by_label("Picture").set_input_files(tmp_path / "plan.png")
    page.get_by_role("button", name="Add map").click()
    expect(page.get_by_role("heading", name="Place cameras on Ground floor")).to_be_visible()
    image = page.locator(".plan img")
    until(lambda: image.evaluate("i => i.naturalWidth"))
    size = image.bounding_box()
    image.click(position={"x": size["width"] * 0.25, "y": size["height"] * 0.5})
    expect(page.get_by_label("Percent from the left")).to_have_value(re.compile("^2[45]"))
    page.get_by_role("button", name="Save place").click()
    expect(page.get_by_text("Synthetic is placed.")).to_be_visible()

    db = ui.rig.world.db
    db.expire_all()
    camera = db.query(Camera).one()
    assert (camera.plan_x, camera.plan_y) == pytest.approx((0.25, 0.5), abs=0.01)
    rule = Rule(camera=camera, name="Gate", kind="enter", severity="low", days=list(range(7)))
    db.add(rule)
    db.flush()
    service.raise_alert(db, rule.id, utcnow())
    db.commit()
    viewer = ui.open()
    ui.sign_in(viewer, "viewer")
    viewer.get_by_role("link", name="Map").click()
    expect(viewer.locator(".pin .count")).to_have_count(0)  # viewers are not told of alerts
    page.get_by_role("link", name="Back to map").click()
    expect(page.locator(".pin .count")).to_contain_text("1")
    expect(page.locator(".pin")).to_contain_text("Online")
    ui.shot(page, "map")
    page.locator(".pin").click()
    expect(page.get_by_role("heading", name="Synthetic")).to_be_visible()
    page.goto(f"{ui.base}/map/")
    page.get_by_role("link", name="Delete this map").click()
    page.get_by_role("button", name="Delete map").click()
    expect(page.get_by_text("No map yet.")).to_be_visible()


def test_recording_and_saving_footage(ui, tmp_path, monkeypatch):
    from datetime import timedelta

    from godseye.alerts import service
    from godseye.alerts.models import Rule
    from godseye.cameras.models import Camera
    from godseye.core.config import get_settings
    from godseye.core.db import new_session, utcnow
    from godseye.footage.models import Footage
    from godseye.footage.recorder import Recorder

    monkeypatch.setattr(get_settings(), "recordings_dir", str(tmp_path / "rec"))
    monkeypatch.setattr(get_settings(), "recordings_min_free_gb", 0)
    camera = ui.rig.add({"type": "file", "filename": "sample.mp4"})
    halt, errors = threading.Event(), []

    def record():
        recorder = Recorder()
        while not halt.wait(1):
            try:
                with new_session() as db:
                    recorder.step(db)
            except Exception as exc:
                errors.append(exc)

    thread = threading.Thread(target=record)
    thread.start()
    try:
        page = ui.open()
        ui.sign_in(page, "site_admin")
        page.get_by_role("link", name="Recordings").click()
        expect(page.get_by_text("No camera is recording.")).to_be_visible()
        page.goto(f"{ui.base}/cameras/edit/?id={camera}")
        page.get_by_label("Recording").select_option("always")
        page.get_by_role("button", name="Save changes").click()
        expect(page.get_by_text("Recording", exact=True)).to_be_visible(timeout=30000)

        db = ui.rig.world.db

        def first():
            db.expire_all()
            db.rollback()
            row = db.query(Footage).order_by(Footage.started_at).first()
            return row and row.ended_at - row.started_at > timedelta(seconds=12) and row

        row = until(first, 40)
        began = row.started_at
        rule = Rule(camera=db.query(Camera).one(), name="Gate", kind="enter", severity="low")
        rule.days = list(range(7))
        db.add(rule)
        db.flush()
        service.raise_alert(db, rule.id, began + timedelta(seconds=14))
        db.commit()

        page.get_by_role("link", name="Alerts").click()
        page.get_by_role("link", name="Gate").click()
        page.get_by_role("link", name="Watch the recording").click()
        assert playing(page)
        # Playing began at the moment asked for, 10 seconds before the alert.
        position = page.evaluate("() => document.querySelector('video').currentTime")
        assert 3.5 < position < 11, position
        expect(page.locator(".day i").first).to_be_visible()
        expect(page.locator(".day a")).to_have_count(1)
        ui.shot(page, "recording")

        page.get_by_role("link", name="Save this as a file").click()
        local = page.evaluate(
            """ms => ms.map(m => new Date(m - new Date(m).getTimezoneOffset() * 60000)
                 .toISOString().slice(0, 19))""",
            [(began + timedelta(seconds=s)).timestamp() * 1000 for s in (3, 8)],
        )
        page.get_by_label("From", exact=True).fill(local[0])
        page.get_by_label("To", exact=True).fill(local[1])
        page.get_by_label("Why").fill("Asked for by the owner")
        page.get_by_role("button", name="Save", exact=True).click()
        button = page.get_by_role("link", name=re.compile("^Download"))
        expect(button).to_be_visible(timeout=20000)
        ui.shot(page, "saved")
        with page.expect_download() as download:
            button.click()
        assert download.value.suggested_filename.startswith("Synthetic_")
        assert download.value.path().stat().st_size > 10000
        page.get_by_role("link", name="Delete this file").click()
        page.get_by_role("button", name="Delete file").click()
        expect(page.get_by_text("Nothing saved.")).to_be_visible()

        # Nothing at that time.
        page.goto(f"{ui.base}/recordings/?camera={camera}&at=2026-01-05T10:00:00Z")
        expect(page.get_by_text("There is no footage here.")).to_be_visible()
        expect(page.get_by_text("Nothing was recorded on this day")).to_be_visible()

        # What has expired is listed as deleted.
        ui.rig.admin.patch(f"/api/v1/cameras/{camera}", json={"record_mode": "off"})

        def finished():
            db.expire_all()
            db.rollback()
            return not db.query(Footage).filter_by(writing=True).count()

        until(finished, 30)
        db.query(Footage).update({"ended_at": utcnow() - timedelta(days=8)})
        db.commit()
        boss = ui.open()
        ui.sign_in(boss, "org_admin")
        boss.goto(f"{ui.base}/sites/recordings/?id={ui.rig.world.site.id}")
        expect(boss.get_by_label("Days")).to_have_value("7")

        def deleted():
            db.expire_all()
            db.rollback()
            return not db.query(Footage).filter_by(deleted_at=None).count()

        until(deleted, 20)
        assert not list((tmp_path / "rec" / f"cam-{camera}").iterdir())
        boss.reload()
        expect(boss.get_by_text("Its time was over")).to_be_visible()
        ui.shot(boss, "deleted")
        guard = ui.open()
        ui.sign_in(guard, "viewer")
        expect(guard.get_by_role("link", name="Recordings")).to_have_count(0)
    finally:
        halt.set()
        thread.join()
    assert errors == []


def test_setting_up_a_gateway(ui):
    from datetime import timedelta

    from godseye.core.db import new_session, utcnow
    from godseye.gateways import service
    from godseye.gateways.models import Gateway

    page = ui.open()
    ui.sign_in(page, "org_admin")
    page.goto(f"{ui.base}/sites/view/?id={ui.rig.world.site.id}")
    expect(page.get_by_text("This server connects to the cameras itself")).to_be_visible()
    page.get_by_role("link", name="Set up a gateway").click()
    page.get_by_role("link", name="Set up a gateway").click()
    page.get_by_role("button", name="Set up the gateway").click()
    lines = page.locator("pre").inner_text().splitlines()
    assert lines[0] == f"GODSEYE_CENTRAL_URL={ui.base}"
    key = lines[1].removeprefix("GODSEYE_GATEWAY_KEY=")
    with new_session() as db:
        assert service.by_key(db, key)
    ui.shot(page, "gateway-key")
    page.get_by_role("link", name="I have copied it").click()
    expect(page.get_by_role("heading", name="Not connected yet")).to_be_visible()

    def report(seen_at, **more):
        with new_session() as db:
            services = {"recorder": {"seconds_ago": 2, "detail": {}}}
            more = {"services": services, "waiting": 0, "refused": 0, "clock_seconds": 0} | more
            db.query(Gateway).update({"seen_at": seen_at, "report": more})
            db.commit()

    report(utcnow() + timedelta(minutes=5), waiting=12, clock_seconds=-90.2)
    expect(page.get_by_role("heading", name="Connected", exact=True)).to_be_visible()
    expect(page.get_by_text("12 reports still to come.")).to_be_visible()
    expect(page.get_by_text("differs from this server by 90 seconds")).to_be_visible()
    ui.shot(page, "gateway")
    report(utcnow() - timedelta(hours=2))
    expect(page.get_by_role("heading", name="Not connected", exact=True)).to_be_visible()
    page.get_by_role("link", name="Overview").click()
    expect(page.get_by_text("Main is not connected since")).to_be_visible()
    page.goto(f"{ui.base}/sites/gateway/?id={ui.rig.world.site.id}")
    page.get_by_role("link", name="Remove the gateway").click()
    page.get_by_role("button", name="Remove the gateway").click()
    expect(page.get_by_role("link", name="Set up a gateway")).to_be_visible()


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


def test_find_a_vehicle_by_its_plate(ui):
    cv2 = pytest.importorskip("cv2", reason="needs the 'vision' extra")
    import numpy as np
    from test_vehicles import seen

    world = ui.rig.world
    gate, yard = (
        Camera(site=world.site, name=n, source_type="file", source_ref="a.mp4", enabled=False)
        for n in ("Gate", "Yard")
    )
    world.db.add_all([gate, yard])
    world.db.commit()
    for camera, plate, ago in ((gate, "DL1CAB1234", 9), (yard, "DL1CAB1234", 4), (yard, None, 2)):
        sighting = seen(world, camera, plate, ago, "car" if plate else "motorcycle")
        picture = cv2.imencode(".jpg", np.full((240, 320, 3), (90, 120, 60), np.uint8))[1]
        sighting.picture = picture.tobytes() if plate else None
    world.db.commit()

    page = ui.open()
    ui.sign_in(page, "org_admin")
    page.get_by_role("link", name="Vehicles", exact=True).click()
    expect(page.locator("tbody tr")).to_have_count(3)
    page.get_by_role("link", name="Turn it on").click()
    page.get_by_role("link", name="Main", exact=True).click()
    page.get_by_role("link", name="Change number plates").click()
    page.get_by_role("checkbox", name="Read the number plates").check()
    page.get_by_label("Why").fill("Knowing which vehicles enter the yard")
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Read, and forgotten 24 hours")).to_be_visible()

    page.get_by_role("link", name="Vehicles", exact=True).click()
    expect(page.locator("tbody tr")).to_have_count(3)
    ui.shot(page, "vehicles")
    page.get_by_label("Number plate").fill("cab 12")
    page.get_by_role("button", name="Search").click()
    expect(page.locator("tbody tr")).to_have_count(2)
    page.locator("tbody").get_by_role("link", name="Car", exact=True).first.click()
    expect(page.get_by_role("heading", name="DL1CAB1234")).to_be_visible()
    expect(page.locator("ol.plain li")).to_have_count(2)
    ui.shot(page, "vehicle")

    page.goto(f"{ui.base}/alerts/rules/new/?camera={gate.id}")
    page.get_by_label("Name").fill("Stolen vehicles")
    page.get_by_label("Raise an alert when").select_option("plate")
    page.get_by_label("Number plates").fill("mh 12 de 0001\nDL-1C-AB-1234")
    ui.shot(page, "plate-rule")
    page.get_by_role("button", name="Add rule").click()
    expect(page.get_by_text("DL1CAB1234, MH12DE0001")).to_be_visible()

    page.get_by_role("link", name="Vehicles", exact=True).click()
    page.locator("tbody").get_by_role("link", name="Car", exact=True).first.click()
    page.get_by_role("link", name="Erase this plate").click()
    page.get_by_role("button", name="Erase for good").click()
    expect(page.locator("tbody tr")).to_have_count(3)
    expect(page.get_by_text("DL1CAB1234")).to_have_count(0)
