import pytest

SITES = "/api/v1/sites"


def names(client):
    return {s["name"] for s in client.get(SITES).json()}


@pytest.mark.parametrize(
    "role,expected",
    [
        ("super_admin", {"Main", "Annex", "Elsewhere"}),
        ("org_admin", {"Main", "Annex"}),
        ("auditor", {"Main", "Annex"}),
        ("site_admin", {"Main"}),
        ("operator", {"Main"}),
        ("viewer", {"Main"}),
        ("other_admin", {"Elsewhere"}),
    ],
)
def test_site_visibility(world, role, expected):
    assert names(world.as_(role)) == expected


def test_out_of_scope_site_looks_missing(world, missing_id):
    client = world.as_("operator")
    hidden = client.get(f"{SITES}/{world.site2.id}")
    absent = client.get(f"{SITES}/{missing_id}")
    assert hidden.status_code == absent.status_code == 404
    assert hidden.json()["error"]["message"] == absent.json()["error"]["message"]


@pytest.mark.parametrize("role", ["site_admin", "operator", "auditor", "viewer"])
def test_only_org_admins_change_sites_and_networks(world, role):
    client = world.as_(role)
    url = f"{SITES}/{world.site.id}"
    networks = {"networks": ["192.168.1.0/24"], "justification": "Camera network"}
    assert client.post(SITES, json={"name": "X"}).status_code == 403
    assert client.put(url, json={"name": "X"}).status_code == 403
    assert client.put(f"{url}/authorized-networks", json=networks).status_code == 403
    assert client.post(f"{url}/locations", json={"kind": "zone", "name": "Z"}).status_code == 403


def test_org_admin_cannot_change_a_foreign_site(world):
    url = f"{SITES}/{world.foreign_site.id}"
    assert world.as_("org_admin").put(url, json={"name": "Mine"}).status_code == 404


def test_create_site_ignores_foreign_org(world):
    body = {"name": "Yard", "organization_id": str(world.other_org.id)}
    created = world.as_("org_admin").post(SITES, json=body)
    assert created.status_code == 201
    assert created.json()["organization_id"] == str(world.org.id)
    assert created.json()["authorized_networks"] == []


def test_authorizing_networks_is_audited(world):
    client = world.as_("org_admin")
    body = {
        "networks": ["192.168.1.0/24", "192.168.1.0/24"],
        "justification": "Our own camera VLAN",
    }
    response = client.put(f"{SITES}/{world.site.id}/authorized-networks", json=body)
    assert response.json()["authorized_networks"] == ["192.168.1.0/24"]
    entry = client.get("/api/v1/audit", params={"action": "site.networks_authorized"}).json()[0]
    assert entry["actor_email"] == "org_admin@example.test"
    assert entry["details"]["justification"] == "Our own camera VLAN"


@pytest.mark.parametrize(
    "network",
    [
        "0.0.0.0/0", "10.0.0.0/8", "127.0.0.0/24", "169.254.169.254/32", "224.0.0.0/24",
        "192.168.1.5/24", "::1/128", "::ffff:127.0.0.1/128", "fe80::/64", "cameras.local",
        "0.0.0.0/32",
    ],
)  # fmt: skip
def test_unsafe_networks_are_rejected(world, network):
    body = {"networks": [network], "justification": "Camera network"}
    url = f"{SITES}/{world.site.id}/authorized-networks"
    assert world.as_("org_admin").put(url, json=body).status_code == 422


@pytest.mark.parametrize(
    "extra", [{"timezone": "Mars/Base"}, {"latitude": 12.0}, {"latitude": 91, "longitude": 0}]
)
def test_invalid_site_fields(world, extra):
    assert world.as_("org_admin").post(SITES, json={"name": "X", **extra}).status_code == 422


def test_location_tree(world):
    client = world.as_("org_admin")
    url = f"{SITES}/{world.site.id}/locations"

    def add(kind, parent=None, at=url):
        return client.post(at, json={"kind": kind, "name": kind, "parent_id": parent})

    building = add("building").json()["id"]
    floor = add("floor", building).json()["id"]
    assert add("zone", floor).status_code == 201
    assert add("zone").status_code == 201
    assert add("floor").status_code == 422
    assert add("building", building).status_code == 422
    assert add("floor", building, f"{SITES}/{world.site2.id}/locations").status_code == 404
    assert client.delete(f"{url}/{building}").status_code == 409  # not empty
    assert len(client.get(url).json()) == 4


def test_only_super_admin_manages_organizations(world):
    assert world.as_("org_admin").get("/api/v1/organizations").status_code == 403
    client = world.as_("super_admin")
    assert client.post("/api/v1/organizations", json={"name": "Third"}).status_code == 201
    assert len(client.get("/api/v1/organizations").json()) == 3
