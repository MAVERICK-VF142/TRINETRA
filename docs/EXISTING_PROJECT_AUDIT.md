# Audit of the old TRINETRA project

*December 2026, at commit `393b307`. The code described here has since been removed and remains in the git history.*

**Verdict: a single-video demo that no longer runs. We are starting again and carrying over no code.**

TRINETRA is one 405-line script, `app.py`, plus a copy of an open-source tracking library. It has no
camera support, server, database, user accounts, recording, alerts or tests.

## How we checked

"Tested" means we ran the relevant code or requested the link. "Read" means the conclusion comes from
the source. We could not run `app.py` from start to finish because its files can no longer be downloaded.

## What it does

`app.py` opens one file, `Dependencies/Test.mp4`, and cuts each frame into six side-by-side strips.
YOLOv10x looks for people, cars and motorcycles in each strip, Deep SORT gives them numbers, and the
result appears in desktop windows.

## What the old README claimed

| Claim | Reality |
|---|---|
| Select an object by clicking on it | Not implemented. There is no mouse handling. |
| Shows object coordinates in real time | Not implemented. It draws boxes and ID numbers. |
| 360° video support | Flat crops with no projection. Only the middle third of the image height is examined. |
| Real time | Never measured. It runs the largest YOLOv10 model six times per frame. |
| Use the `yolov10e.pt` weights | The code loads `yolov10x.pt`. The contributing guide named a third model. |
| MIT license | The license file is MPL-2.0. |

## Defects

| # | Finding | Evidence |
|---|---|---|
| 1 | **Cannot start from a fresh clone.** Both Google Drive downloads, the tracking model and the test video, return 404. | Tested |
| 2 | **Crashes when nothing is detected.** The tracker raises `IndexError` on a frame with no detections. | Tested |
| 3 | **OSNet is loaded but never used.** `extract_features` is never called, so there is no OSNet re-identification. | Read |
| 4 | **IDs do not carry across strips.** The boundary code hands back the ID the object already had. The strips do not overlap, so an object on a seam can be detected as two. | Read |
| 5 | **Appearance features are unreliable.** The tracking network stays in training mode, so an object's features depend on what else is in the frame. | Tested |
| 6 | **Model mismatches are hidden.** Weights load with `strict=False`, which ignores missing layers. | Read |
| 7 | **Boundaries are hardcoded** for video 5760 pixels wide. | Read |
| 8 | **Dead code.** The motion threshold is a random number that is never used, and neither is the saliency function. | Read |
| 9 | **Windows refresh inside the per-object loop**, so the picture freezes when nothing is tracked. | Read |

## Security

- Model files come from a personal Drive link with no checksum and are loaded with `torch.load`, which can run code hidden in the file.
- The bundled `webserver/` has no sign-in, a fallback secret key in the source, debug mode on, and a committed `.env`. The camera address in that file is a placeholder, not a real credential.
- `.github/workflows/pr-checker.yml` pastes the pull request text straight into a shell script, so a pull request author can run commands in that job.
- `.github/workflows/issue-reminder.yml` contains two copies of itself joined by a stray sentence. The duplicate keys make it invalid.

## Dependencies and licenses

The pinned packages date from 2024. They still resolve on Python 3.11 but not on 3.14, because
PyTorch 2.3.0 has no build for it.

| Component | License | Effect on us |
|---|---|---|
| This repository | MPL-2.0 | Keep |
| `deep_sort_pytorch` | MIT | Not reused |
| Bundled YOLOv5 | GPL-3.0 | Not used by `app.py`; do not copy from it |
| Ultralytics (YOLOv10) | AGPL-3.0 | Would place source-sharing duties on anyone offering TRINETRA over a network; not a default dependency |
| `torchreid` (OSNet) | MIT | Not needed |

## What happens to each part

| Part | Decision |
|---|---|
| Person and vehicle detection | Rebuilt behind a replaceable model interface |
| Deep SORT | Replaced by ByteTrack within a camera; appearance is used only between cameras |
| OSNet | The idea returns as the God's Eye feature, implemented anew. The old code loaded the model but never used it |
| Six-strip 360° view | Dropped. It can return later as a proper fisheye or panoramic camera feature |
| `app.py` and its folders | Removed. Git history keeps them |

Three old issues are still open. #36 (no re-ID) is now the central planned feature, #53 (video report) overlaps with the
planned analytics, and #32 (saliency) describes code that has been removed.
