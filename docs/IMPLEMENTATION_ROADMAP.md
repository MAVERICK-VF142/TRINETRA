# Implementation roadmap

Each phase ends with working, tested software. A phase is done when its exit check passes, not when its code is written.

| Phase | Delivers | Exit check | State |
|---|---|---|---|
| 1. Audit and design | These documents | Direction agreed | Done |
| 2. Backend foundation | Database, sign-in, MFA, roles, sites, audit log | Each role is tested against what it must not do | Done |
| 3. Cameras and streams | Registration, ONVIF, encrypted credentials, health, playback tokens | A synthetic camera is registered, watched, unplugged and recovered in an automated test | Done |
| 4. Live dashboard | Overview, camera grid, administration | An operator can do the daily work without the API | Done |
| 5. AI detection and God's Eye | Workers, detection, tracking, person IDs across cameras | Published speed and matching accuracy; overload does not affect live video | Done |
| 6. Events and alerts | Rules, merging, routing, incidents | Repeated detections produce one alert | Done |
| 7. Recording | Policies, retention, playback, export | Expired footage is shown to be deleted | Done |
| 8. Gateways | Offline operation, sync, gateway identity | A site is cut off, reconnected, and has no lost or duplicate events | Done |
| 9. Hardening | Security review, load and failure tests | No open high-severity findings | Done: see the [review](SECURITY_REVIEW.md) |
| 10. Production | Deployment, backup, upgrade, full guides | A clean machine is installed and restored using the guide alone | Done: see [what is not covered](#left-out-of-phase-10) |

### What Phase 3 has not proved

- **No real camera has been connected.** RTSP was tested with a synthetic camera, and ONVIF with a simulated device.
- **USB cameras** are supported in the code but have not been tried with a device.
- **Hikvision, Dahua and Axis** addresses follow the published patterns and have not been tried on their hardware.

### Left out of Phase 6

- **Unusual movement** has no rule. Rules for a camera that is covered, moved or gives no picture exist.
- **Vehicles** get a type, and at sites that allow it their number plate, which connects cameras. Accuracy has not been measured for either,
  and Indian plates have not been tried. See [number plates](AI_ENGINE.md#number-plates).
- **Email** was tested with a stand-in mail server, not a real one. There are no text messages or phone notifications.
- **The site map** is a drawing that you upload. Map images from an outside service would tell it where the sites are.

### Left out of Phase 7

- **Load has not been measured.** Nobody has recorded many high-resolution cameras for days yet.
- **Footage is not encrypted by TRINETRA.** Use an encrypted disk.
- **H.265 footage** plays only in browsers that support it. Exports are copied as recorded, so they are H.265 too.

### Left out of Phase 8

- **Two real places have not been tried.** The tests run a complete second machine as separate processes on one computer, and cut
  its connection at random.
- **ONVIF search** does not work for a site with a gateway, because the central server cannot reach its network. Use RTSP.
- **Outlines over live video** are not shown for cameras behind a gateway.
- **Live video from a gateway is sent as the camera makes it.** A slow upload line needs a camera set to a lower quality.
- **An outage longer than the site keeps data** loses what expired meanwhile, because privacy limits come first. That is 24 hours for
  people and 30 days for alerts, unless changed.

### Left out of Phase 10

- **What was tested**: Debian 13 in a virtual machine, without a graphics card, with one camera playing a video file. This covered installing, live
  video over HTTPS, recording, a restart of the machine, an upgrade, a broken upgrade that undid itself, and restoring a backup on a
  second new machine.
- **Not tried**: a real camera, a graphics card with the installer (`--gpu`), Ubuntu, and arm64.
- **Recordings are not in the backup.** They are too large for it.
- **No packages for Docker or Kubernetes.** One machine with systemd is the only supported way.

## Order of work

Phases 2 to 4 come first because a reliable camera viewer is useful without AI, while AI on unreliable streams is not.
Testing and security run through every phase. Phase 9 is a review, not the point where they begin.

## Main risks

| Risk | Response |
|---|---|
| AI is too slow on ordinary CPUs | Small models, low analysis rates, lower-resolution streams; measure before promising |
| Camera brands behave differently | Adapters per manufacturer, and testing on real hardware before claiming support |
| H.265 cameras do not play in every browser | Detect and warn; prefer an H.264 secondary stream |
| False alarms make operators ignore alerts | Merging, thresholds and review statistics |
| Storage fills up | Required retention limits and disk monitoring |
| Misuse for unlawful surveillance | No names or faces, re-identification off by default and logged, approved networks only |
| Wrong matches between people | Show confidence, measure accuracy, let operators correct, never act automatically |
| Re-identification models are often trained on research-only data | Check the terms of every model before selling; train our own if needed |
| The scope is very large | Finish each phase before starting the next |

## Testing without cameras

Automated tests use generated video served by a local mock camera. We never test against real surveillance
feeds or cameras we do not own.

## Starting hardware

The first AI test machine has 8 GB of RAM and an NVIDIA GTX 1650. Its measured speed is in the [AI engine](AI_ENGINE.md#speed) guide.

Planning estimates for development, not measured requirements: a 4-core CPU, 8 GB of RAM and an SSD for a few
cameras, plus an NVIDIA GPU for AI on many. Recording storage depends on bitrate:
one camera at 4 Mbit/s uses about 43 GB a day.
