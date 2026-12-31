# Security and failure review

Done by the developers on 31 December 2026, for Phase 9. It is not an independent audit. Have one done before protecting anything
important with TRINETRA.

## What was found and fixed

Each has a test in `backend/tests/test_hardening.py`, except where noted. The tests failed before the fix.

| Severity | Problem | Fix |
|---|---|---|
| High | Anybody could make the server check many passwords at once, at 64 MB each, until its memory was full | At most 4 checks at a time |
| High | A burst of requests could lock up the whole API: requests kept a database connection while queueing for a thread, and all threads waited for a connection | Only as many requests are let in as there are threads and connections |
| High | A hacked gateway could send a playlist in place of a video. Making an export could then have read other files on the central server | Only files that start as MP4 are accepted |
| High | After a restart of the database, camera monitoring, detection and deletion of old footage stopped for good | They connect again by themselves |
| Medium | Requests of any size were read into memory before sign-in | 1 MB limit, except for uploads, which have their own |
| Medium | Requests waiting for a slow site could use up all workers | At most 16 wait at a time; reports from gateways have workers of their own |
| Medium | A hacked gateway could fill the central disk with files nobody asked for | Only files that somebody is waiting for are accepted |
| Medium | Text of a pull request ran as part of a command in a GitHub workflow | It is passed as data. No test |
| Low | A gateway could store numbers that made pages fail | They are refused |
| Low | Unusual text or a missing database gave an unclear error | Clear errors, 422 and 503 |
| Low | The API documentation page loaded scripts from an outside server | Off unless `GODSEYE_API_DOCS=true` |

## What was checked without finding a problem

- Sign-in: hashing, limits on guessing, sessions, two-step codes that work once, and no hints about which accounts exist.
- Every API route needs sign-in, and each role was tested against what it must not do, also across organisations.
- Commands for ffmpeg and the media server are built from checked values only. Camera addresses must be in an approved network.
- Pages run only their own scripts, and cannot be shown inside other sites.
- `npm audit` and `pip-audit` knew of no vulnerabilities in the dependencies on that day.

## What remains

- **A gateway is trusted about its own site.** Whoever controls it can invent people and alerts there, but not elsewhere.
- **ffmpeg and OpenCV read video from cameras and gateways.** A flaw in them could be used by a hacked camera. Keep them up to date, and
  run TRINETRA as a user without other rights.
- **An attacker with many addresses can block one account from signing in** for 15 minutes at a time.
- **Not tested:** real cameras, a full disk outside the recordings folder, and an attack by someone other than the authors.

## Load

`scripts/load_test.py`, on a small computer with 2 processor cores that also ran the simulated users. With 100 cameras, 100,000
sightings, 10,000 alerts and 288,000 recorded files:

| Situation | Result |
|---|---|
| One page at a time | 13 to 153 ms |
| 30 open dashboards | Half within 22 ms, 95% within 57 ms, none failed |
| The same, while 60 others wait for a site that does not answer | Half within 1.4 s, slowest 2 s, none failed. Before the fix 46 failed and some took a minute |

This measures the backend only, not video or detection. For those, see [AI engine](AI_ENGINE.md#speed).
