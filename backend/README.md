# TRINETRA backend

Sign-in with MFA, roles, users, organisations, sites, approved camera networks, an audit log, cameras, live streams, following people between cameras, alerts, incidents, site plans and recording.
See the [roadmap](../docs/IMPLEMENTATION_ROADMAP.md) for what is still missing.

## Quick start on Linux

This keeps the database, Python, caches and logs inside the project folder. Put the
[uv](https://docs.astral.sh/uv/) binary on your `PATH` or in `.tools/`, then run from the top folder:

```bash
scripts/devserver.sh setup
scripts/devserver.sh start
scripts/devserver.sh cli create-admin you@example.com
```

`scripts/devserver.sh stop` stops everything. After that, deleting the folder removes it all.

Build the dashboard first if you want the web interface: `cd web && npm ci && npm run build`. It is then at
<http://127.0.0.1:8000/>. To use it from another computer, open an SSH tunnel and visit the same address there:

```bash
ssh -L 8000:127.0.0.1:8000 -L 8888:127.0.0.1:8888 -L 8889:127.0.0.1:8889 -L 8189:127.0.0.1:8189 user@server
```

## Run it with your own PostgreSQL

You need Python 3.11 or newer, uv and PostgreSQL. From this folder:

```bash
uv sync
cp .env.example .env
uv run godseye generate-secrets      # paste the output into .env, and set the database URL
uv run alembic upgrade head
uv run godseye create-admin you@example.com
uv run uvicorn godseye.main:create_app --factory
```

Live video needs two more processes, each in its own terminal in the top folder and this folder respectively:

```bash
python3 scripts/fetch_mediamtx.py && .tools/mediamtx deploy/mediamtx.yml
uv run godseye supervisor
```

Following people needs the models and one more process. Use the `vision-gpu` extra on a machine with an NVIDIA graphics card:

```bash
python3 ../scripts/fetch_models.py models
uv sync --extra vision
uv run godseye vision
```

Alerts can also go out by email. Set the `GODSEYE_SMTP_` settings in `.env`, then run one more process:

```bash
uv run godseye mailer
```

Recording needs a folder and one more process. Set `GODSEYE_RECORDINGS_DIR` in `.env`, then run this on the same machine as the
media server, as a user who may delete its files:

```bash
uv run godseye recorder
```

With `GODSEYE_API_DOCS=true`, interactive API documentation is at <http://127.0.0.1:8000/docs>. It loads scripts from an outside server. To install a server for real use, see the [installation guide](../docs/INSTALLATION.md).

## Test it

```bash
uv sync --extra vision
uv run pytest -n 2
uv run ruff check .
```

The tests start their own temporary PostgreSQL, so there is nothing to set up. The end-to-end
ones need MediaMTX from `scripts/fetch_mediamtx.py`, a built dashboard and Chrome or Chromium; set `GODSEYE_SKIP_MEDIA_TESTS=1` to leave them out.

## Cameras

1. An organisation administrator approves the site's camera networks: `PUT /api/v1/sites/{id}/authorized-networks`.
2. A site administrator finds cameras with `POST /api/v1/sites/{id}/onvif/discover`, or already knows the address.
3. `POST /api/v1/cameras` registers one. The source can be `rtsp`, `vendor` (Hikvision, Dahua, Axis), `onvif`, `usb` or `file`.
4. Its `state` becomes `online` within a few seconds if the stream works.
5. `POST /api/v1/cameras/{id}/playback` returns WebRTC and HLS addresses and a token, which the player sends as `Authorization: Bearer`.

Cameras must be given by IP address. A `file` source plays a video from the media files folder on repeat, for testing.

## God's Eye

1. An organisation administrator turns it on for a site: `PUT /api/v1/sites/{id}/reidentification`.
2. A site administrator turns on `detect_people` for each camera that should look for people.
3. `GET /api/v1/persons` lists who was seen, and `GET /api/v1/persons/{id}` gives their path across cameras.
4. Operators correct mistakes with `POST /api/v1/persons/{id}/merge` and `POST /api/v1/sightings/{id}/split`.

How it works, how accurate it is and which licences apply: [AI engine](../docs/AI_ENGINE.md).

## Alerts and incidents

1. A site administrator adds rules to a camera with `POST /api/v1/cameras/{id}/rules`. The camera must be looking for what the rule watches.
2. `GET /api/v1/alerts` lists what the rules noticed. Repeats join one alert.
3. An operator takes it on with `POST /api/v1/alerts/{id}/handle`, then closes it as real or as a false alarm.
4. If it matters, `POST /api/v1/incidents` opens an incident from it, which collects notes and further alerts.
5. Each person chooses which alerts they get by email with `PUT /api/v1/alerts/email`.

How each rule decides: [AI engine](../docs/AI_ENGINE.md#alert-rules).

## Recordings

1. A site administrator sets a camera's `record_mode` to `always`, or to `alerts` to keep only what surrounds an alert.
2. An organisation administrator sets how many days footage is kept: `PUT /api/v1/sites/{id}/footage-keep`.
3. `GET /api/v1/cameras/{id}/footage` says when there is footage, and `/footage/index.m3u8` plays it.
4. `POST /api/v1/exports` saves up to an hour as an MP4 file with a SHA-256 hash.
5. `GET /api/v1/sites/{id}/deleted-footage` shows what was deleted and why.

How it works: [Target architecture](../docs/TARGET_ARCHITECTURE.md#recording).

## Gateways

1. At the centre, an organisation administrator opens the site and chooses **Set up a gateway**. The key is shown once.
2. The machine at the site is installed like the central one, with an empty database and its own secrets. Add to its `.env`:

   ```
   GODSEYE_CENTRAL_URL=https://the-central-server
   GODSEYE_GATEWAY_KEY=the key
   ```

3. Run `uv run godseye gateway` there, together with the backend, `supervisor`, `vision`, `recorder` and the media server. The mailer is
   not needed. With `scripts/devserver.sh`, put the two lines in `.local/env` and the rest follows.

The central address must be HTTPS, except on the same machine. For a private certificate authority, set `GODSEYE_CENTRAL_CA_FILE`.
The dashboard on the gateway only shows things; everything is changed at the centre.

How it works: [Target architecture](../docs/TARGET_ARCHITECTURE.md#multiple-sites).

## Good to know

- **Block `/internal/` at your reverse proxy.** Only the media server should reach it.
- **The media server holds camera passwords in memory**, and ffmpeg's command line shows the publishing password of a USB or file camera to other users of that machine. Do not share the media host with people you do not trust.
- **Browsers** use an HttpOnly cookie, and must send an `X-GodsEye-CSRF` header (any value) with every write.
- **Other clients** send the token from `/api/v1/auth/login` as `Authorization: Bearer <token>`.
- **Losing the credential key** makes stored secrets unreadable. Back it up separately from the database.
- **To change the credential key**, put a new one first: `k2:<new>,k1:<old>`. New secrets use the first key and old ones stay readable. There is no command to re-encrypt old secrets yet, so keep the old key.
- **The audit log** rejects updates and deletes, but the database owner can still remove that protection.
- **There are no MFA recovery codes yet.** An administrator can reset another user's MFA.
