# Product requirements

TRINETRA lets an organisation manage its own cameras, notice events that matter and review what
happened, on hardware it controls. Everything here is a target. The [roadmap](IMPLEMENTATION_ROADMAP.md)
shows what exists.

## Rollout

1. **First:** one organisation using it on its own premises, on modest hardware.
2. **Later:** other organisations, each with its own installation or strictly separated data.

Separation between organisations is therefore built in from the start, even though the first installation has only one.

## Who it is for

| Person | Needs to |
|---|---|
| Security operator | Watch cameras, handle alerts, open incidents |
| Site administrator | Add cameras and keep them working at their sites |
| Organisation administrator | Manage sites, people and policies, and approve camera networks |
| Auditor | See who did what, without watching video |
| Viewer | Watch the cameras they have been given |
| Super administrator | Run the installation itself |

## Priorities

When these conflict, the higher one wins:

1. Live video stays available.
2. Events are detected and delivered reliably.
3. Footage is recorded and can be found again.
4. Operators can understand many cameras at once.
5. Several sites work as one system.

## Requirements

**Cameras.** Register, edit, disable and retire cameras at any time, with no fixed limit in the code.
Support RTSP, ONVIF, USB, RTSP-capable NVRs and DVRs, and video files for testing. Organise cameras by site,
building, floor, zone and group. Show honest health: a camera whose state is unknown is never shown as online.

**Live view.** Browser playback through WebRTC, with HLS as the fallback. Adjustable grids, full screen and
detection overlays.

**Detection.** People, vehicles and selected objects. On top of those: motion, restricted zones, line crossing,
loitering, crowd density, occupancy, camera obstruction, scene change and unusual movement. Each can be switched
on per camera and has its own confidence threshold and processing rate.

**God's Eye: re-identification.** This is the feature the project is built around.

- Each person seen gets an ID number, such as Person 42.
- When they appear on another camera at the same site, the system proposes the same ID, with a confidence score.
- Operators can open a person and see where and when they were seen, search for similar people, and merge or split wrong matches.
- It works from overall appearance, so a change of clothes starts a new ID. It does not use faces or names.
- It is switched on per site by an organisation administrator. IDs and appearance data expire after a set time, one day by default.
- Searches are recorded in the activity log.

**Events.** Three separate records:

| Record | Meaning | Created by |
|---|---|---|
| Detection | A model saw something | Software |
| Alert | A rule decided someone should look | Software |
| Incident | A person judged that it matters | A person |

Repeated detections are merged so operators are not flooded.

**Recording.** Continuous or event-triggered, set per site and camera. Every recording has a deletion date.
Exports need permission, carry a hash and are logged.

**Multiple sites.** Sites keep monitoring and recording without the central server. Events sync afterwards without duplicates.

**Command centre.** Overview, live view, map, events, analytics, playback and administration. Every number shown comes from stored data.

**Hardware.** Works on a CPU alone, with optional NVIDIA acceleration. When overloaded, it lowers the analysis
rate before it affects live video.

## Out of scope

- Facial recognition, and linking an ID to a name or an identity document.
- Following people between different organisations.
- Any inference of ethnicity, religion, emotion or similar traits.
- Automatic action against a person based on AI output.
- Access to cameras without their owner's authorisation.
- A hosted cloud service run by this project.
