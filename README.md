# TRINETRA

**Many cameras, one view: a self-hosted security camera platform that can follow a person from camera to camera.**

The idea behind TRINETRA is **God's Eye**. Ordinary systems show separate cameras. TRINETRA gives each person an ID number
and recognises them again on the next camera, so an operator sees one path through a site instead of a dozen unrelated clips.

TRINETRA began in 2024 as an experiment in tracking objects in 360° video. It is being rebuilt from scratch, reusing none of that code.

> **Status: early development, not usable yet.** Accounts, sites, cameras, live video,
> the web dashboard, following people between cameras, vehicles, alerts, incidents, recording and gateways for other sites work. The [status table](#status) shows where each part stands.

## What we are building

Most camera systems tie you to one manufacturer, one building or somebody else's cloud.
TRINETRA is meant to run on your own hardware and bring your cameras together:

- **One place for every camera.** RTSP, ONVIF, USB, and compatible NVRs and DVRs, organised by site, building, floor and zone.
- **God's Eye re-identification.** Each person gets an ID that follows them across a site's cameras, with a timeline of where they were seen.
- **Vehicles and number plates.** Cars, motorcycles, buses, trucks and bicycles, with search by plate where a site allows it. Plate reading was only measured on [a few pictures](docs/AI_ENGINE.md#number-plates).
- **Live view in the browser**, without handing camera passwords or addresses to the browser.
- **Useful alerts.** Person and vehicle detection, restricted zones, line crossing, loitering, crowding, listed number plates and blocked cameras.
- **Recording and playback**, with retention limits you set and footage that is deleted on time.
- **Investigation.** Review events, open incidents and export evidence with integrity hashes and an access log.
- **Many sites.** Each site keeps working when its link to the central server drops, then catches up.

### What it will not do

- **No names from faces.** Re-identification compares overall appearance, such as clothing and build. It gives "Person 42", not who they are.
- **No certainty where there is none.** Appearance matches can be wrong, so each one shows its confidence and an operator can correct it.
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
| 2 | Backend, database, sign-in, roles, audit log | Done: see [backend](backend/README.md) |
| 3 | Camera registration and live streams | Done with synthetic cameras; not yet tried on real camera hardware |
| 4 | Live dashboard | Done |
| 5 | AI detection and God's Eye re-identification | Done: see [measured accuracy](docs/AI_ENGINE.md#accuracy) |
| 6 | Events, alerts, incidents and the site map | Done: see [what is not covered](docs/IMPLEMENTATION_ROADMAP.md#left-out-of-phase-6) |
| 7 | Recording and playback | Done: see [what is not covered](docs/IMPLEMENTATION_ROADMAP.md#left-out-of-phase-7) |
| 8 | Gateways and multiple sites | Done: see [what is not covered](docs/IMPLEMENTATION_ROADMAP.md#left-out-of-phase-8) |
| 9 | Security hardening | Done: see the [review](docs/SECURITY_REVIEW.md) |
| 10 | Production deployment and full documentation | Done: see [installing](docs/INSTALLATION.md) and [what was tested](docs/IMPLEMENTATION_ROADMAP.md#left-out-of-phase-10) |

A part is marked done only when it is in the repository and its tests pass.

## Documentation

| Document | What it covers |
|---|---|
| [Product requirements](docs/PRODUCT_REQUIREMENTS.md) | Who it is for, what it must do, what is out of scope |
| [Installing](docs/INSTALLATION.md) | Installing, backing up, restoring and upgrading a server |
| [User guide](docs/USER_GUIDE.md) | Adding cameras, following people, alerts, recordings and accounts |
| [Target architecture](docs/TARGET_ARCHITECTURE.md) | Components, technology choices and the reasons for them |
| [Implementation roadmap](docs/IMPLEMENTATION_ROADMAP.md) | The ten phases, what finishes each one, and the main risks |
| [AI engine](docs/AI_ENGINE.md) | How people are found and followed, measured accuracy and speed, model licences |
| [Security and privacy](docs/SECURITY_AND_PRIVACY.md) | Threats, controls, roles and privacy rules |
| [Audit of the old project](docs/EXISTING_PROJECT_AUDIT.md) | What TRINETRA did, what was broken, and why we are starting again |

To run the backend for development, see its [README](backend/README.md). With `GODSEYE_API_DOCS=true` it
serves its API documentation.

## The old TRINETRA code

The 2024 prototype has been removed. It no longer ran, because the files it downloaded at startup are gone.
It is still in the git history, up to commit `393b307`, and the
[audit](docs/EXISTING_PROJECT_AUDIT.md) explains what it did.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) first. While the foundations are going in, the most useful
help is feedback on the design documents and experience with real camera hardware.

## License

[Mozilla Public License 2.0](LICENSE). Earlier versions of this README said MIT, which did not match
the license file.
