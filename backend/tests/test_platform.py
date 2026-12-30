import json
import logging
import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError


def test_models_match_migrations(alembic_cfg, db):
    command.check(alembic_cfg)


def test_health(world):
    client = world.client()
    assert client.get("/health/live").status_code == 200
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"


def test_every_api_route_requires_sign_in(world):
    client = world.client()
    checked = 0
    for path, methods in client.get("/openapi.json").json()["paths"].items():
        if not path.startswith("/api/") or path == "/api/v1/auth/login":
            continue
        for method in methods:
            url = path.replace("{", "").replace("}", "")
            url = "/".join(str(uuid.uuid4()) if p.endswith("_id") else p for p in url.split("/"))
            response = client.request(method, url, json={})
            assert response.status_code == 401, (method, path, response.text)
            checked += 1
    assert checked >= 15  # guards against the loop matching nothing


def test_audit_scope(world):
    world.as_("other_admin")
    assert world.as_("operator").get("/api/v1/audit").status_code == 403
    emails = {e["actor_email"] for e in world.as_("auditor").get("/api/v1/audit").json()}
    assert "operator@example.test" in emails and "other_admin@example.test" not in emails
    everyone = {e["actor_email"] for e in world.as_("super_admin").get("/api/v1/audit").json()}
    assert "other_admin@example.test" in everyone


@pytest.mark.parametrize("statement", ["DELETE FROM audit_log", "UPDATE audit_log SET action='x'"])
def test_audit_log_is_append_only(world, statement):
    world.login("viewer")
    with pytest.raises(DBAPIError, match="append-only"):
        world.db.execute(text(statement))
    world.db.rollback()


def test_failed_login_is_audited(world):
    body = {"email": "viewer@example.test", "password": "nope"}
    world.client().post("/api/v1/auth/login", json=body)
    entries = world.as_("auditor").get("/api/v1/audit", params={"action": "auth.login_failed"})
    assert entries.json()[0]["details"]["email"] == "viewer@example.test"


def test_unexpected_errors_hide_details(world, monkeypatch):
    from godseye.auth import service

    def boom(*_):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(service, "authenticate", boom)
    response = world.login("viewer")
    assert response.status_code == 500 and "secret detail" not in response.text


def test_encryption_binds_owner_and_supports_rotation(monkeypatch):
    from godseye.core import crypto
    from godseye.core.config import get_settings

    owner = uuid.uuid4()
    token = crypto.encrypt_json({"password": "s3cret"}, owner)
    assert crypto.decrypt_json(token, owner) == {"password": "s3cret"}
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt_json(token, uuid.uuid4())
    old = get_settings().credential_keys.get_secret_value()
    monkeypatch.setenv("GODSEYE_CREDENTIAL_KEYS", f"k2:{'A' * 43}=,{old}")
    get_settings.cache_clear()
    try:
        assert crypto.needs_rotation(token)
        assert crypto.decrypt_json(token, owner) == {"password": "s3cret"}
        assert not crypto.needs_rotation(crypto.encrypt_json({}, owner))
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def test_logs_redact_url_credentials():
    from godseye.core.logging import JsonFormatter

    record = logging.makeLogRecord({"msg": "failed rtsp://admin:hunter2@10.0.0.5/live"})
    line = JsonFormatter().format(record)
    assert "hunter2" not in line and "10.0.0.5" in json.loads(line)["msg"]
