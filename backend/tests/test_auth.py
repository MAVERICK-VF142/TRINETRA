import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pyotp
import pytest
from conftest import PASSWORD
from sqlalchemy import select, update

LOGIN = "/api/v1/auth/login"
ME = "/api/v1/auth/me"


def code_of(response):
    return response.json()["error"]["code"]


def test_login_and_logout(world):
    client = world.as_("operator")
    assert client.get(ME).json()["user"]["email"] == "operator@example.test"
    assert client.post("/api/v1/auth/logout").status_code == 204
    assert client.get(ME).status_code == 401


def test_email_is_case_insensitive(world):
    body = {"email": " Operator@Example.TEST ", "password": PASSWORD}
    assert world.client().post(LOGIN, json=body).status_code == 200


def test_unknown_user_and_wrong_password_look_the_same(world):
    client = world.client()
    wrong = client.post(LOGIN, json={"email": "operator@example.test", "password": "nope"})
    unknown = client.post(LOGIN, json={"email": "nobody@example.test", "password": "nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"]["message"] == unknown.json()["error"]["message"]


def test_cookie_flags_and_csrf(world):
    client = world.client()
    response = client.post(LOGIN, json={"email": "operator@example.test", "password": PASSWORD})
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie
    assert client.get(ME).status_code == 200
    refused = client.post("/api/v1/auth/logout")
    assert (refused.status_code, code_of(refused)) == (403, "csrf")
    ok = client.post("/api/v1/auth/logout", headers={"X-GodsEye-CSRF": "1"})
    assert ok.status_code == 204


def test_token_is_stored_hashed(world):
    from godseye.auth.models import AuthSession

    token = world.login("viewer").json()["token"]
    assert token not in world.db.scalars(select(AuthSession.token_hash)).all()


@pytest.mark.parametrize("column,age", [("last_used_at", 31), ("expires_at", 1)])
def test_sessions_expire(world, column, age):
    from godseye.auth.models import AuthSession
    from godseye.core.db import utcnow

    client = world.as_("viewer")
    past = utcnow() - timedelta(minutes=age)
    world.db.execute(update(AuthSession).values({column: past}))
    world.db.commit()
    assert client.get(ME).status_code == 401


def test_throttle_blocks_even_the_right_password_but_only_there(world):
    client = world.client()
    for _ in range(5):
        client.post(LOGIN, json={"email": "operator@example.test", "password": "nope"})
    blocked = world.login("operator")
    assert (blocked.status_code, code_of(blocked)) == (429, "too_many_attempts")
    assert "retry-after" in blocked.headers
    assert world.login("operator", ip="10.1.1.1").status_code == 200


def test_throttle_covers_password_spraying(world):
    client = world.client()
    for i in range(30):
        client.post(LOGIN, json={"email": f"user{i}@example.test", "password": "nope"})
    assert world.login("operator").status_code == 429


def test_stolen_session_cannot_guess_the_password(world):
    client = world.as_("viewer")
    body = {"current_password": "guess", "new_password": "another long password"}
    codes = [client.post("/api/v1/auth/password", json=body).status_code for _ in range(6)]
    assert codes == [403] * 5 + [429]


def test_password_change_ends_other_sessions(world):
    first, second = world.as_("viewer"), world.as_("viewer")
    body = {"current_password": PASSWORD, "new_password": "another long password"}
    assert first.post("/api/v1/auth/password", json=body).status_code == 204
    assert first.get(ME).status_code == 200
    assert second.get(ME).status_code == 401
    assert world.login("viewer").status_code == 401


def test_validation_errors_do_not_echo_passwords(world):
    body = {"current_password": PASSWORD, "new_password": "hunter2"}
    response = world.as_("viewer").post("/api/v1/auth/password", json=body)
    assert response.status_code == 422
    assert "hunter2" not in response.text and PASSWORD not in response.text


@pytest.fixture
def mfa(world):
    client = world.as_("operator")
    start = client.post("/api/v1/auth/mfa/start", json={"password": PASSWORD})
    totp = pyotp.TOTP(start.json()["secret"])
    confirm = client.post(
        "/api/v1/auth/mfa/confirm", json={"code": totp.at(time.time() - totp.interval)}
    )
    assert confirm.status_code == 204
    return totp


def test_mfa_login(world, mfa):
    assert code_of(world.login("operator")) == "mfa_required"
    assert code_of(world.login("operator", code="000000")) == "invalid_mfa_code"
    code = mfa.now()
    assert world.login("operator", code=code).status_code == 200
    assert code_of(world.login("operator", code=code)) == "invalid_mfa_code"  # replay


def test_mfa_code_works_once_under_concurrency(world, mfa):
    code = mfa.now()
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: world.login("operator", code=code), range(4)))
    assert sorted(r.status_code for r in results) == [200, 401, 401, 401]


def test_mfa_secret_is_encrypted(world, mfa):
    from godseye.auth.models import User

    query = select(User.totp_secret_encrypted).where(User.email == "operator@example.test")
    assert mfa.secret not in world.db.scalar(query)
