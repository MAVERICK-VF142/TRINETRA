import pytest
from conftest import PASSWORD

from godseye.auth.permissions import Role

USERS = "/api/v1/users"


def new_user(role="viewer", **extra):
    return {
        "email": "new@example.test",
        "display_name": "New",
        "password": "a long enough password",
        "role": role,
        **extra,
    }


@pytest.mark.parametrize("role", ["site_admin", "operator", "auditor", "viewer"])
def test_other_roles_cannot_manage_users(world, role):
    client = world.as_(role)
    assert client.get(USERS).status_code == 403
    assert client.post(USERS, json=new_user()).status_code == 403


def test_org_admin_creates_only_in_own_org(world):
    body = new_user(organization_id=str(world.other_org.id), site_ids=[str(world.site.id)])
    created = world.as_("org_admin").post(USERS, json=body)
    assert created.status_code == 201
    assert created.json()["organization_id"] == str(world.org.id)


@pytest.mark.parametrize("role", ["super_admin", "org_admin"])
def test_org_admin_cannot_escalate(world, role):
    client = world.as_("org_admin")
    assert client.post(USERS, json=new_user(role)).status_code == 403
    target = world.users["viewer"].id
    assert client.patch(f"{USERS}/{target}", json={"role": role}).status_code == 403


def test_org_admin_cannot_touch_super_foreign_or_self(world):
    client = world.as_("org_admin")
    for key, status in [("super_admin", 404), ("other_admin", 404), ("org_admin", 409)]:
        url = f"{USERS}/{world.users[key].id}"
        assert client.patch(url, json={"is_active": False}).status_code == status, key


def test_cannot_assign_a_foreign_site(world):
    body = new_user(site_ids=[str(world.foreign_site.id)])
    assert world.as_("org_admin").post(USERS, json=body).status_code == 404


def test_deactivation_ends_sessions_at_once(world):
    victim = world.as_("operator")
    url = f"{USERS}/{world.users['operator'].id}"
    assert world.as_("org_admin").patch(url, json={"is_active": False}).status_code == 200
    assert victim.get("/api/v1/auth/me").status_code == 401
    assert world.login("operator").status_code == 401


def test_admin_password_reset_is_audited_without_the_password(world):
    admin = world.as_("org_admin")
    secret = "brand new password 1"
    url = f"{USERS}/{world.users['viewer'].id}"
    assert admin.patch(url, json={"new_password": secret}).status_code == 200
    entry = admin.get("/api/v1/audit", params={"action": "user.updated"})
    assert entry.json()[0]["details"]["password_reset"] is True
    assert secret not in entry.text


def test_duplicate_email_conflicts(world):
    client = world.as_("org_admin")
    body = new_user(email="VIEWER@example.test")
    response = client.post(USERS, json=body)
    assert (response.status_code, response.json()["error"]["code"]) == (409, "conflict")


def test_every_role_has_permissions():
    from godseye.auth.permissions import ROLE_PERMISSIONS

    assert set(ROLE_PERMISSIONS) == set(Role)


def test_cli_creates_a_working_admin(world, monkeypatch, capsys):
    from godseye.cli import create_admin

    monkeypatch.setenv("GODSEYE_ADMIN_PASSWORD", PASSWORD)
    create_admin("Root@Example.test", "Root")
    body = {"email": "root@example.test", "password": PASSWORD}
    assert world.client().post("/api/v1/auth/login", json=body).status_code == 200
    with pytest.raises(SystemExit):
        create_admin("root@example.test", "Root")
