# GOD'S EYE backend

Sign-in with MFA, roles, users, organisations, sites, buildings, floors and zones, approved camera networks and an
audit log. Cameras and video come next; see the [roadmap](../docs/IMPLEMENTATION_ROADMAP.md).

## Run it for development

You need Python 3.11 or newer, [uv](https://docs.astral.sh/uv/) and PostgreSQL. From this folder:

```bash
uv sync
cp .env.example .env
uv run godseye generate-secrets      # paste the output into .env, and set the database URL
uv run alembic upgrade head
uv run godseye create-admin you@example.com
uv run uvicorn godseye.main:create_app --factory
```

Interactive API documentation is then at <http://127.0.0.1:8000/docs>. Production deployment is not covered yet.

## Test it

```bash
uv run pytest -n 2
uv run ruff check .
```

The tests start their own temporary PostgreSQL, so there is nothing to set up.

## Good to know

- **Browsers** use an HttpOnly cookie, and must send an `X-GodsEye-CSRF` header (any value) with every write.
- **Other clients** send the token from `/api/v1/auth/login` as `Authorization: Bearer <token>`.
- **Losing the credential key** makes stored secrets unreadable. Back it up separately from the database.
- **To change the credential key**, put a new one first: `k2:<new>,k1:<old>`. New secrets use the first key and old ones stay readable. There is no command to re-encrypt old secrets yet, so keep the old key.
- **The audit log** rejects updates and deletes, but the database owner can still remove that protection.
- **There are no MFA recovery codes yet.** An administrator can reset another user's MFA.
