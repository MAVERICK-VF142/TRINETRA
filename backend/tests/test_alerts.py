import smtplib
import threading
import uuid
from datetime import timedelta

import pytest

from godseye.alerts import mailer, service
from godseye.alerts.models import Alert, AlertEvent, Email, Rule
from godseye.cameras.models import Camera, CameraState, CameraStatus
from godseye.core.config import get_settings
from godseye.core.db import new_session, utcnow
from godseye.incidents.models import Incident
from godseye.people.models import Person, Sighting

RULE = {"name": "Back door", "kind": "enter", "points": [[0, 0], [1, 0], [1, 1]]}


@pytest.fixture
def yard(world):
    world.camera = Camera(
        site=world.site, name="Yard", source_type="file", source_ref="a.mp4", enabled=True
    )
    world.annex = Camera(site=world.site2, name="Annex", source_type="file", source_ref="a.mp4")
    world.db.add_all([world.camera, world.annex])
    world.db.commit()
    return world


def add_rule(world, camera=None, **more):
    values = {"name": "Back door", "kind": "enter", "severity": "medium", "days": list(range(7))}
    rule = Rule(camera=camera or world.camera, **(values | more))
    world.db.add(rule)
    world.db.commit()
    return rule


def fire(world, rule, minutes_ago=0.0, **more):
    at = utcnow() - timedelta(minutes=minutes_ago)
    alert = service.raise_alert(world.db, rule.id, at, **more)
    world.db.commit()
    return alert


# --- Rules -------------------------------------------------------------------------------


def test_managing_rules(yard):
    url = f"/api/v1/cameras/{yard.camera.id}/rules"
    assert yard.as_("operator").post(url, json=RULE).status_code == 403
    assert yard.as_("other_admin").post(url, json=RULE).status_code == 404
    manager = yard.as_("site_admin")
    created = manager.post(url, json=RULE | {"starts": "22:00", "ends": "06:00"})
    assert created.status_code == 201, created.text
    rule = created.json()
    assert rule["camera_name"] == "Yard" and rule["starts"] == "22:00:00"
    assert manager.post(f"/api/v1/cameras/{yard.annex.id}/rules", json=RULE).status_code == 404
    changed = manager.put(f"/api/v1/rules/{rule['id']}", json=RULE | {"enabled": False}).json()
    assert changed["enabled"] is False and changed["starts"] is None
    assert len(yard.as_("operator").get("/api/v1/rules").json()) == 1
    assert yard.as_("viewer").get("/api/v1/rules").status_code == 403
    assert manager.delete(f"/api/v1/rules/{rule['id']}").status_code == 204
    actions = {e["action"] for e in yard.as_("auditor").get("/api/v1/audit").json()}
    assert {"rule.created", "rule.updated", "rule.deleted"} <= actions


@pytest.mark.parametrize(
    "wrong",
    [
        {"points": [[0, 0], [1, 1]]},
        {"points": [[0, 0], [1, 0], [1.2, 1]]},
        {"kind": "line"},
        {"kind": "line", "points": [[0.5, 0.5], [0.5, 0.5]]},
        {"kind": "loiter"},
        {"kind": "crowd"},
        {"kind": "camera_down"},
        {"people": False},
        {"starts": "22:00"},
        {"starts": "22:00", "ends": "22:00"},
        {"days": []},
        {"days": [7]},
    ],
)
def test_rules_that_make_no_sense_are_refused(yard, wrong):
    url = f"/api/v1/cameras/{yard.camera.id}/rules"
    assert yard.as_("site_admin").post(url, json=RULE | wrong).status_code == 422


# --- Alerts ------------------------------------------------------------------------------


def test_repeats_join_one_alert(yard):
    rule, other = add_rule(yard), add_rule(yard, name="Other")
    first = fire(yard, rule, 25)
    # Each is within 10 minutes of the one before, though not of the first.
    assert fire(yard, rule, 17).id == fire(yard, rule, 9).id == first.id
    assert fire(yard, other, 9).id != first.id
    yard.db.refresh(first)
    assert first.times == 3
    assert yard.db.query(AlertEvent).filter_by(alert_id=first.id).count() == 3


def test_a_long_pause_or_a_closed_alert_starts_a_new_one(yard):
    rule = add_rule(yard)
    old, recent = fire(yard, rule, 30), fire(yard, rule, 5)
    assert old.id != recent.id
    operator = yard.as_("operator")
    closed = operator.post(f"/api/v1/alerts/{recent.id}/close", json={"outcome": "false_alarm"})
    assert closed.status_code == 200
    assert fire(yard, rule).id not in (old.id, recent.id)
    [listed] = operator.get("/api/v1/rules").json()
    assert (listed["alerts"], listed["false_alarms"]) == (3, 1)


def test_a_cause_that_lasts_keeps_its_alert_current(yard):
    rule = add_rule(yard)
    alert = fire(yard, rule, 30)
    for ago in (22, 14, 6):
        service.still_applies(yard.db, rule.id, utcnow() - timedelta(minutes=ago))
        yard.db.commit()
    assert fire(yard, rule).id == alert.id
    yard.db.refresh(alert)
    assert alert.times == 2


def test_simultaneous_repeats_still_make_one_alert(yard):
    rule_id, at, barrier = add_rule(yard).id, utcnow(), threading.Barrier(6)

    def hit():
        with new_session() as db:
            barrier.wait()
            service.raise_alert(db, rule_id, at)
            db.commit()

    threads = [threading.Thread(target=hit) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert yard.db.query(Alert).one().times == 6


def test_rules_that_are_off_or_gone_raise_nothing(yard):
    assert fire(yard, add_rule(yard, enabled=False)) is None
    assert service.raise_alert(yard.db, uuid.uuid4(), utcnow()) is None


def test_operator_handles_and_closes(yard):
    alert = fire(yard, add_rule(yard, severity="high"), picture=lambda: b"\xff\xd8jpeg")
    operator, url = yard.as_("operator"), f"/api/v1/alerts/{alert.id}"
    assert operator.get("/api/v1/alerts/counts").json() == {
        "new": 1,
        "handling": 0,
        "cameras": {str(yard.camera.id): 1},
    }
    assert operator.get(f"{url}/picture").content == b"\xff\xd8jpeg"
    handled = operator.post(f"{url}/handle").json()
    assert (handled["state"], handled["handler"]) == ("handling", "operator")
    closed = operator.post(f"{url}/close", json={"outcome": "real", "note": " Delivery "}).json()
    assert (closed["state"], closed["note"]) == ("closed", "Delivery")
    assert operator.post(f"{url}/close", json={"outcome": "real"}).status_code == 409
    assert operator.post(f"{url}/handle").status_code == 409
    assert operator.get("/api/v1/alerts").json() == []
    assert len(operator.get("/api/v1/alerts?state=closed").json()) == 1


@pytest.mark.parametrize(
    ("who", "status"), [("viewer", 403), ("auditor", 403), ("other_admin", 404)]
)
def test_who_may_see_alerts(yard, who, status):
    alert = fire(yard, add_rule(yard), picture=lambda: b"x")
    client, url = yard.as_(who), f"/api/v1/alerts/{alert.id}"
    assert client.get(url).status_code == status
    assert client.get(f"{url}/picture").status_code == status
    assert client.post(f"{url}/handle").status_code == status
    assert client.post(f"{url}/close", json={"outcome": "real"}).status_code == status
    incident = client.post("/api/v1/incidents", json={"title": "x", "alert_id": str(alert.id)})
    assert incident.status_code == status


def test_operators_see_only_their_sites(yard):
    alert = fire(yard, add_rule(yard, yard.annex))
    operator = yard.as_("operator")
    assert operator.get("/api/v1/alerts").json() == []
    assert operator.get(f"/api/v1/alerts/{alert.id}").status_code == 404
    assert operator.get("/api/v1/alerts/counts").json()["new"] == 0


def sighted(world, number):
    person = Person(id=uuid.uuid4(), site_id=world.site.id, number=number)
    sighting = Sighting(
        id=uuid.uuid4(), camera_id=world.camera.id, started_at=utcnow(), ended_at=utcnow()
    )
    world.db.add(person)
    world.db.flush()
    sighting.person_id = person.id
    world.db.add(sighting)
    world.db.commit()
    return person, sighting


def test_alert_names_the_people_and_erasing_one_removes_the_picture(yard):
    (one, seen), (_, seen_too) = sighted(yard, 1), sighted(yard, 2)
    gone = uuid.uuid4()  # erased just before the alert was stored
    alert = fire(yard, add_rule(yard), sightings=[seen.id, seen_too.id, gone], picture=lambda: b"x")
    operator, url = yard.as_("operator"), f"/api/v1/alerts/{alert.id}"
    assert [p["number"] for p in operator.get(url).json()["persons"]] == [1, 2]
    assert yard.as_("org_admin").delete(f"/api/v1/persons/{one.id}").status_code == 204
    after = operator.get(url).json()
    assert [p["number"] for p in after["persons"]] == [2] and after["has_picture"] is False
    assert operator.get(f"{url}/picture").status_code == 404


# --- Cameras that stop working -----------------------------------------------------------


def test_camera_down_raises_one_alert_per_breakdown(yard):
    from godseye.streams.supervisor import Supervisor

    rule = add_rule(yard, kind="camera_down", seconds=60)
    now = utcnow()
    status = CameraStatus(
        camera_id=yard.camera.id,
        state=CameraState.OFFLINE,
        detail="No stream",
        since=now - timedelta(seconds=30),
        checked_at=now,
        tracks=[],
    )
    yard.db.add(status)
    yard.db.commit()
    supervisor = Supervisor(media=object())

    def check(state=CameraState.OFFLINE, minutes=None):
        status.state = state
        if minutes is not None:
            status.since = utcnow() - timedelta(minutes=minutes)
        yard.db.flush()
        supervisor._check_rules(yard.db, [(yard.camera, status)])
        yard.db.commit()
        return yard.db.query(Alert).order_by(Alert.first_at).all()

    assert check() == []  # not long enough yet
    assert check(CameraState.UNKNOWN, 5) == []  # nobody knows
    [alert] = check(CameraState.OFFLINE, 5)
    assert alert.detail == "No stream" and alert.rule_id == rule.id
    [alert] = check()
    assert alert.times == 1
    closed = yard.as_("operator").post(f"/api/v1/alerts/{alert.id}/close", json={"outcome": "real"})
    assert closed.status_code == 200
    assert len(check()) == 1  # still the same breakdown, which was dealt with
    yard.db.query(AlertEvent).update({"at": utcnow() - timedelta(hours=1)})
    assert len(check(CameraState.STALLED, 5)) == 2


# --- Incidents ---------------------------------------------------------------------------


def test_an_incident_from_start_to_finish(yard):
    rule = add_rule(yard)
    first, second = fire(yard, rule, 40), fire(yard, rule, 5)
    elsewhere = fire(yard, add_rule(yard, yard.annex))
    operator = yard.as_("operator")
    opened = operator.post(
        "/api/v1/incidents", json={"title": "Break-in", "alert_id": str(first.id), "note": "Seen"}
    )
    assert opened.status_code == 201, opened.text
    incident = opened.json()
    url = f"/api/v1/incidents/{incident['id']}"
    assert incident["number"] == 1 and incident["evidence"][0]["outcome"] == "real"
    assert incident["evidence"][0]["state"] == "closed"

    assert operator.post(f"{url}/notes", json={"text": "Called the police"}).status_code == 200
    attach = {"alert_id": str(second.id)}
    assert operator.post(f"{url}/alerts", json=attach).json()["alerts"] == 2
    assert operator.post(f"{url}/alerts", json=attach).status_code == 409
    foreign = {"alert_id": str(elsewhere.id)}
    assert yard.as_("org_admin").post(f"{url}/alerts", json=foreign).status_code == 422
    assert operator.get(f"/api/v1/alerts/{first.id}").json()["incident_number"] == 1

    assert operator.post(f"{url}/close", json={"summary": "Two people caught"}).status_code == 200
    assert operator.post(f"{url}/notes", json={"text": "More"}).status_code == 409
    assert operator.get("/api/v1/incidents").json() == []
    story = operator.post(f"{url}/reopen").json()
    assert [e["kind"] for e in story["entries"]] == [
        "opened",
        "note",
        "alert",
        "closed",
        "reopened",
    ]
    assert yard.as_("other_admin").get(url).status_code == 404
    # The activity log says that something was written, not what.
    assert "police" not in str(yard.as_("auditor").get("/api/v1/audit").json())


def test_incident_without_an_alert(yard):
    operator = yard.as_("operator")
    body = {"title": "Lost bag"}
    assert operator.post("/api/v1/incidents", json=body).status_code == 422
    body["site_id"] = str(yard.site.id)
    assert operator.post("/api/v1/incidents", json=body).json()["number"] == 1
    assert operator.post("/api/v1/incidents", json=body).json()["number"] == 2
    body["site_id"] = str(yard.site2.id)
    assert operator.post("/api/v1/incidents", json=body).status_code == 404


def test_expiry(yard):
    admin = yard.as_("org_admin")
    keep = f"/api/v1/sites/{yard.site.id}/alert-keep"
    assert yard.as_("site_admin").put(keep, json={"days": 10}).status_code == 403
    assert admin.put(keep, json={"days": 366}).status_code == 422
    assert admin.put(keep, json={"days": 10}).status_code == 204
    rule, day = add_rule(yard), 24 * 60
    kept_id = fire(yard, rule, 9 * day).id
    fire(yard, rule, 11 * day)
    ids = {}
    for name, ago in (("open", 20), ("closed", 21)):
        alert = fire(yard, rule, ago * day)
        body = {"title": name, "alert_id": str(alert.id)}
        ids[name] = (admin.post("/api/v1/incidents", json=body).json()["id"], alert.id)
    incident = yard.db.get(Incident, uuid.UUID(ids["closed"][0]))
    incident.closed_at = utcnow() - timedelta(days=11)
    yard.db.commit()
    service.forget_expired(yard.db)
    yard.db.commit()
    yard.db.expire_all()
    assert {a.id for a in yard.db.query(Alert)} == {kept_id, ids["open"][1]}
    assert str(yard.db.query(Incident).one().id) == ids["open"][0]


# --- Email -------------------------------------------------------------------------------


class FakeMail:
    def __init__(self):
        self.sent, self.broken = [], False

    def send_message(self, message):
        if self.broken:
            raise smtplib.SMTPServerDisconnected("gone")
        self.sent.append(message)

    def close(self):
        pass


@pytest.fixture
def mail(monkeypatch):
    fake = FakeMail()
    monkeypatch.setattr(mailer, "connect", lambda: fake)
    monkeypatch.setattr(get_settings(), "smtp_host", "mail.example.test")
    monkeypatch.setattr(get_settings(), "mail_from", "trinetra@example.test")
    return fake


def ask_for(world, who, level):
    response = world.as_(who).put("/api/v1/alerts/email", json={"level": level})
    return response.status_code


def test_email_goes_to_those_who_asked_and_may_see_it(yard, mail):
    assert ask_for(yard, "operator", "high") == 200
    assert ask_for(yard, "org_admin", "low") == 200
    assert ask_for(yard, "other_admin", "low") == 200
    assert ask_for(yard, "viewer", "low") == 403
    rule = add_rule(yard, name="Back\ndoor", severity="medium")
    fire(yard, rule)
    fire(yard, rule)  # joins, so it is not sent again
    assert mailer.send_due(yard.db) == 1
    [message] = mail.sent
    assert message["To"] == "org_admin@example.test"
    assert message["Subject"] == "[medium] Back door: Yard, Main"
    assert "/alerts/view/?id=" in message.get_content()

    fire(yard, add_rule(yard, severity="high"))
    assert mailer.send_due(yard.db) == 2
    fire(yard, add_rule(yard, yard.annex, severity="high"))
    assert mailer.send_due(yard.db) == 1  # the operator does not see that site
    assert mailer.send_due(yard.db) == 0


def test_email_waits_for_a_broken_mail_server_and_checks_access_again(yard, mail):
    ask_for(yard, "operator", "low")
    ask_for(yard, "org_admin", "low")
    fire(yard, add_rule(yard))
    mail.broken = True
    assert mailer.send_due(yard.db) == 0
    assert mailer.send_due(yard.db) == 0  # not due again yet
    waiting = yard.db.query(Email).all()
    assert [w.attempts for w in waiting] == [1, 1]
    for w in waiting:
        w.due_at = utcnow()
    yard.users["operator"].is_active = False
    yard.db.commit()
    mail.broken = False
    mailer.send_due(yard.db)
    assert [m["To"] for m in mail.sent] == ["org_admin@example.test"]
    assert yard.db.query(Email).count() == 0


def test_nothing_is_queued_without_a_mail_server(yard):
    ask_for(yard, "operator", "low")
    fire(yard, add_rule(yard))
    assert yard.db.query(Email).count() == 0


# --- Site plans --------------------------------------------------------------------------

PNG = b"\x89PNG\r\n\x1a\nrest"


def test_plans_and_placing_cameras(yard):
    admin, url = yard.as_("org_admin"), f"/api/v1/sites/{yard.site.id}/plans"
    assert yard.as_("site_admin").post(f"{url}?name=G", content=PNG).status_code == 403
    assert admin.post(f"{url}?name=G", content=b"<svg onload='x'/>").status_code == 422
    too_large = admin.post(f"{url}?name=G", content=PNG + bytes(8 * 1024 * 1024))
    assert too_large.status_code == 413
    plan = admin.post(f"{url}?name=Ground", content=PNG)
    assert plan.status_code == 201, plan.text
    plan_id = plan.json()["id"]
    picture = yard.as_("viewer").get(f"/api/v1/plans/{plan_id}/image")
    assert picture.content == PNG and picture.headers["content-type"] == "image/png"
    assert yard.as_("other_admin").get(f"/api/v1/plans/{plan_id}/image").status_code == 404

    place = {"plan_id": plan_id, "x": 0.25, "y": 0.5}
    spot = f"/api/v1/cameras/{yard.camera.id}/position"
    assert yard.as_("operator").put(spot, json=place).status_code == 403
    assert yard.as_("site_admin").put(spot, json=place).status_code == 204
    assert admin.put(spot, json=place | {"x": 1.5}).status_code == 422
    elsewhere = f"/api/v1/cameras/{yard.annex.id}/position"
    assert admin.put(elsewhere, json=place).status_code == 422
    [listed] = yard.as_("viewer").get("/api/v1/plans").json()
    assert listed["cameras"] == [{"camera_id": str(yard.camera.id), "x": 0.25, "y": 0.5}]

    assert admin.delete(f"/api/v1/plans/{plan_id}").status_code == 204
    assert yard.as_("viewer").get("/api/v1/plans").json() == []
