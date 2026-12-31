# Target architecture

This is the design we are building towards, not a description of finished software.

## Shape

One backend application with clear internal modules, plus separate processes for the work that needs to
scale or keep running by itself.

| Component | Job | Where it runs |
|---|---|---|
| Backend | Accounts, sites, cameras, events, incidents, audit log | Central |
| Stream supervisor | Keeps the media server in step with the camera list and records camera health | Each gateway |
| MediaMTX | Pulls camera streams, serves WebRTC and HLS, writes recordings | Each gateway |
| AI worker | Reads frames, detects, tracks, sends events | At the site or on a GPU machine |
| Recorder | Lists footage, deletes it on time and prepares exports | Same machine as MediaMTX |
| Gateway | Connects a site to the central server, sends what happened and does what it asks | Each gateway |
| Mailer | Sends alerts by email, and tries again when the mail server is down | Central |
| Command centre | The web interface | Central |
| PostgreSQL | System of record | Central |

We are not splitting the backend into microservices. Only video processing needs to scale separately.

## Technology choices

| Choice | Why | License |
|---|---|---|
| FastAPI, SQLAlchemy, Alembic | Typed APIs, mature database tools, versioned schema changes | MIT |
| PostgreSQL | One dependable database, including for the first version of job queues | PostgreSQL |
| **MediaMTX** for media | RTSP in; WebRTC, HLS and recording out; control API and external sign-in checks | MIT |
| ONNX Runtime for detection | Runs on CPU and NVIDIA without installing PyTorch on every worker | MIT |
| YOLOX as the first model | Permissive license and small variants suited to CPUs | Apache-2.0 |
| ByteTrack | Follows people within one camera using movement alone | MIT |
| Youtu ReID through ONNX | Turns a picture of a person into numbers that can be compared between cameras | Apache-2.0; its training data must be checked before commercial use, see [AI engine](AI_ENGINE.md#models-and-licences) |
| YOLOv9-t and CCT-XS through ONNX | Find and read number plates | MIT; see [AI engine](AI_ENGINE.md#models-and-licences) |
| Next.js and TypeScript | Command centre | MIT, Apache-2.0 |

**go2rtc** (MIT) is a good alternative, strong on unusual camera protocols. We start with MediaMTX alone
because it also covers recording and access control. go2rtc could later sit in front of it for cameras it cannot read.

**Redis** is not in the first version. We will add a stream broker only if measurements show PostgreSQL cannot keep up.

**Models** sit behind an interface. YOLOv10 through Ultralytics can be an optional add-on, but not a default,
because it is AGPL-3.0.

## Watching a camera

```mermaid
sequenceDiagram
  participant B as Browser
  participant A as Backend
  participant M as MediaMTX
  participant C as Camera
  M->>C: Pull stream with stored credentials
  B->>A: Ask to watch camera
  A->>A: Check role and site
  A-->>B: Short-lived token
  B->>M: Connect with token
  M->>A: Is this token valid?
  A-->>M: Yes
  M-->>B: Live video
```

The browser never receives the camera's address or password.

We tried this contract against MediaMTX 1.23.0 with a synthetic camera. Three results shaped the design:

- **Access is checked once, when a viewer connects.** Someone whose access is removed would keep watching, so the backend records each viewer and the supervisor disconnects those who lose access.
- **The API hides stored passwords**, so the supervisor cannot compare them. It re-applies settings when it starts. Re-applying identical settings did not interrupt the stream.
- **A path's `online` field stays true when the camera is unreachable.** Health uses `ready` and whether bytes are still arriving.

## Recording

- MediaMTX writes each camera's stream, unchanged, to files of 30 seconds. File names are the time they start.
- The recorder lists the files in the database. When their time is over it deletes the file first and only then marks it as deleted.
  The mark stays for 90 days as a record of what was deleted, when and why.
- MediaMTX has its own limit, one day longer, in case the recorder is not running.
- **Only around alerts** means that everything is recorded, and what has no alert from 30 seconds before to 60 seconds after is
  deleted about 5 minutes later.
- When the disk has less free space than the set limit, the oldest footage goes early. That is shown on the site's page.
- The browser gets a playlist from the backend, which checks the role and site for every file.
- An export joins files without re-encoding. Its SHA-256 is stored, so a changed copy can be told from the original.

## God's Eye: following a person between cameras

1. The worker detects people and ByteTrack follows each one within a camera.
2. For each track it keeps a few of the clearest views and turns them into an appearance vector.
3. The worker compares that vector with recent people at the same site. A close match gets the same person ID; otherwise a new one is made.
4. Two people in the same picture never get the same ID. The same moment on two cameras is allowed, because their views may overlap.
5. The score is stored with every match. Unclear matches are shown as suggestions, not merged.

Vectors stay at the site, are deleted when they expire, and are never compared between organisations.

## Multiple sites

A site can have a gateway: a machine with the same software and a database of its own. Detection, alerts and recording use only that
database, so they go on when the connection breaks. A site without a gateway is handled by the central server itself.

- The gateway calls the central server about once a second over HTTPS. It needs no public address and no open ports.
- Each gateway has its own key, which can be replaced or revoked. It can only write about its own site.
- **Each kind of data has one owner.** Cameras, rules, settings, and how alerts are handled belong to the centre. What was seen, who
  is who, and which footage exists belong to the site. So the two never have to be merged.
- **Nothing is lost or doubled.** Database triggers note every changed row in the same transaction as the change. The gateway sends
  the present state of those rows under their own IDs, and strikes them off once the centre has stored them. Requests are numbered,
  so that a late one cannot undo a newer one.
- **Corrections go to the site.** Merging and splitting people needs a connection. Erasing works at once at the centre, and the site
  follows as soon as it is back. Until then it cannot bring the person back.
- Recordings stay at the site. When somebody watches or exports one, the gateway sends those files, and the centre deletes its copy
  within 6 hours. Live video is sent only while somebody watches.
- A camera rule for "no picture" also applies when the whole site stops reporting.

## Data

Organisations contain sites. Sites contain a tree of buildings, floors and zones, and cameras belong to a site.
Users belong to one organisation and see either all of its sites or the ones assigned to them.
Retired cameras keep their record so that old evidence still makes sense, but their credentials are erased.

## Capacity

Measured so far: one machine with a small graphics card, in the [AI engine](AI_ENGINE.md#speed) guide. We make no claims beyond that.
