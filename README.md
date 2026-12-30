# GOD'S EYE

**A self-hosted platform for running, watching and reviewing many security cameras across many sites.**

GOD'S EYE is the successor to TRINETRA, a 2024 experiment in tracking objects in 360° video.
We are rebuilding it from scratch. The old code stays for now as history, and nothing new depends on it.

> **Status: early development, not usable yet.** The design is done and the backend is being
> written. There is no release to install. The [status table](#status) shows where each part stands.

## What we are building

Most camera systems tie you to one manufacturer, one building or somebody else's cloud.
GOD'S EYE is meant to run on your own hardware and bring your cameras together:

- **One place for every camera.** RTSP, ONVIF, USB, and compatible NVRs and DVRs, organised by site, building, floor and zone.
- **Live view in the browser**, without handing camera passwords or addresses to the browser.
- **Useful alerts.** Person and vehicle detection, restricted zones, line crossing, loitering, crowding and blocked cameras.
- **Recording and playback**, with retention limits you set and footage that is deleted on time.
- **Investigation.** Review events, open incidents and export evidence with integrity hashes and an access log.
- **Many sites.** Each site keeps working when its link to the central server drops, then catches up.

### What it will not do

- **No facial recognition, biometric identification or following a person's identity between cameras.** Tracking numbers are temporary, anonymous and limited to one camera.
- **No automatic accusations.** A detection, an alert and a verified incident are three different things, and only a person can verify an incident.
- **No access to cameras you are not authorised to use.** Discovery and registration are limited to networks an administrator has approved.
- **No "unlimited cameras" claims.** We will publish capacity figures once we have measured them.

## How it fits together

```mermaid
flowchart LR
  subgraph Site["Each site"]
    C[Cameras and NVRs] --> G["Gateway<br/>MediaMTX, recording"]
    G --> W["AI workers"]
  end
  subgraph Central["Central server"]
    API["Backend<br/>FastAPI"] --> DB[(PostgreSQL)]
    UI["Command centre<br/>Next.js"] --> API
  end
  W -- events --> API
  G -- health and sync --> API
  G -- "live video, on request" --> UI
```

Video stays at the site unless someone asks to watch it. A small installation can run everything on one machine.
More detail is in [Target architecture](docs/TARGET_ARCHITECTURE.md).

## Status

| Phase | Part | State |
|---|---|---|
| 1 | Audit, requirements and architecture | Done |
| 2 | Backend, database, sign-in, roles, audit log | In progress, not in the repository yet |
| 3 | Camera registration and live streams | Designed; the MediaMTX approach has been tried with a synthetic camera |
| 4 | Live dashboard | Planned |
| 5 | AI detection and tracking | Planned |
| 6 | Events, alerts and incidents | Planned |
| 7 | Recording and playback | Planned |
| 8 | Gateways and multiple sites | Planned |
| 9 | Security hardening | Planned |
| 10 | Production deployment and full documentation | Planned |

A part is marked done only when it is in the repository and its tests pass.

## Documentation

| Document | What it covers |
|---|---|
| [Product requirements](docs/PRODUCT_REQUIREMENTS.md) | Who it is for, what it must do, what is out of scope |
| [Target architecture](docs/TARGET_ARCHITECTURE.md) | Components, technology choices and the reasons for them |
| [Implementation roadmap](docs/IMPLEMENTATION_ROADMAP.md) | The ten phases, what finishes each one, and the main risks |
| [Security and privacy](docs/SECURITY_AND_PRIVACY.md) | Threats, controls, roles and privacy rules |
| [Audit of the old project](docs/EXISTING_PROJECT_AUDIT.md) | What TRINETRA did, what was broken, and why we are starting again |

Installation, camera setup and API guides will arrive with the features they describe.

## The old TRINETRA code

`app.py`, `Dependencies/`, `deep_sort_pytorch/` and `requirements.txt` belong to the 2024 prototype.
**It no longer runs from a fresh clone**, because the model file it downloads at startup is gone.
Please do not build on it or send fixes for it. We plan to remove it once the new detection engine works.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) first. While the foundations are going in, the most useful
help is feedback on the design documents and experience with real camera hardware.

## License

[Mozilla Public License 2.0](LICENSE). Earlier versions of this README said MIT, which did not match
the license file. Third-party code under `deep_sort_pytorch/` keeps its own licenses, including GPL-3.0
for the bundled YOLOv5.
