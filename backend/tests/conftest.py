import base64
import os
import uuid
from pathlib import Path

os.environ |= {
    "GODSEYE_CREDENTIAL_KEYS": "k1:" + base64.b64encode(b"t" * 32).decode(),
    "GODSEYE_SIGNING_SECRET": "s" * 32,
    "GODSEYE_MEDIA_API_PASSWORD": "m" * 32,
    "GODSEYE_ALLOW_LOOPBACK_SOURCES": "true",  # the synthetic cameras run on this machine
    "GODSEYE_ARGON2_TIME_COST": "1",
    "GODSEYE_ARGON2_MEMORY_KIB": "64",
}

import pixeltable_pgserver as pgserver
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

ROOT = Path(__file__).parents[1]
PASSWORD = "correct horse battery"


@pytest.fixture(scope="session")
def alembic_cfg():
    return Config(ROOT / "alembic.ini")


@pytest.fixture(scope="session", autouse=True)
def database(tmp_path_factory, alembic_cfg):
    """A private PostgreSQL server per test process, with the real migrations applied."""
    server = pgserver.get_server(tmp_path_factory.mktemp("pg"), cleanup_mode="delete")
    url = make_url(server.get_uri()).set(drivername="postgresql+psycopg")
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text("CREATE DATABASE godseye_test"))
    admin.dispose()
    os.environ["GODSEYE_DATABASE_URL"] = url.set(database="godseye_test").render_as_string(False)
    command.upgrade(alembic_cfg, "head")
    yield
    from godseye.core.db import get_engine

    get_engine().dispose()
    server.cleanup()


@pytest.fixture(scope="session")
def site_engine(database):
    """A second database, for a gateway."""
    from godseye.core.db import get_engine

    centre = get_engine().url.render_as_string(False)
    url = make_url(centre).set(database="godseye_site").render_as_string(False)
    # Nobody else is connected between tests, so the migrated database can be copied.
    get_engine().dispose()
    admin = create_engine(make_url(centre).set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text("CREATE DATABASE godseye_site TEMPLATE godseye_test"))
    admin.dispose()
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture
def db(database):
    from godseye.core.db import Base, get_engine, new_session

    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    with get_engine().begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    with new_session() as session:
        yield session


@pytest.fixture(scope="session")
def app(database):
    from godseye.main import create_app

    return create_app()


class World:
    """Two organizations; the first has two sites and a user in every role."""

    def __init__(self, app, db):
        from godseye.auth.models import User
        from godseye.auth.permissions import ORG_WIDE_ROLES, Role
        from godseye.auth.service import hash_password
        from godseye.sites.models import Organization, Site

        self.app, self.db = app, db
        self.org, self.other_org = Organization(name="Home"), Organization(name="Other")
        db.add_all([self.org, self.other_org])
        db.flush()

        def site(name, org):
            return Site(name=name, organization_id=org.id, authorized_networks=[])

        self.site, self.site2 = site("Main", self.org), site("Annex", self.org)
        self.foreign_site = site("Elsewhere", self.other_org)
        password_hash = hash_password(PASSWORD)
        self.users = {}

        def user(key, role, org, sites=()):
            self.users[key] = User(
                email=f"{key}@example.test",
                display_name=key,
                role=role,
                password_hash=password_hash,
                organization_id=org.id if org else None,
                sites=list(sites),
            )

        for role in Role:
            scoped = role not in ORG_WIDE_ROLES and role != Role.SUPER_ADMIN
            org = None if role == Role.SUPER_ADMIN else self.org
            user(role.value, role, org, [self.site] if scoped else [])
        user("other_admin", Role.ORG_ADMIN, self.other_org)
        db.add_all([self.site, self.site2, self.foreign_site, *self.users.values()])
        db.commit()

    def client(self, ip="10.9.9.9"):
        # https, because the session cookie is Secure.
        return TestClient(
            self.app, base_url="https://test", client=(ip, 1), raise_server_exceptions=False
        )

    def login(self, key, ip="10.9.9.9", **extra):
        return self.client(ip).post(
            "/api/v1/auth/login",
            json={"email": self.users[key].email, "password": PASSWORD, **extra},
        )

    def as_(self, key):
        response = self.login(key)
        assert response.status_code == 200, response.text
        client = self.client()
        client.headers["Authorization"] = f"Bearer {response.json()['token']}"
        return client


@pytest.fixture
def world(app, db):
    return World(app, db)


@pytest.fixture
def missing_id():
    return uuid.uuid4()
