# PLAN

Status values: `todo`, `doing`, `review`, `accepted`, `blocked`.

**Now:** Phase 0A, the live app. On 2026-12-29 the owner asked for a real UI that does the processing while they watch, instead of scripts run beforehand. Phase 0 accuracy work follows, done through the app.

## Phase 0A: Live app

The owner opens a video, calibrates the court, clicks themself, presses Start and watches tracking happen.

| # | Task | Owner | Status | Evidence |
|---|---|---|---|---|
| A1 | Project setup, shared schemas, engine, demo video with known truth | cv-engineer | accepted | Demo: right person 93.0%, 0 wrong rows, owner median error 0.19 m near and 0.48 m far, distance 23% short (11% on tracked stretches) |
| A2 | API and live UI | app-engineer | accepted | Build and lint clean, 34 web and 84 API tests pass. Full flow checked in a browser by the orchestrator |
| A3 | Integration on the demo video | app-engineer | accepted | Orchestrator ran it in a browser: live tracking at about 2x real time on Iris Xe |
| A3b | Fix: opponent labelled as owner after an end change; court point order; layout shift while clicking; file picker; pause at end changes | cv-engineer, app-engineer | accepted | Demo: 0 wrong rows saved. Checked in a browser by the orchestrator |
| A4 | Independent check | qa-reviewer | accepted | Verdict: REJECT. See `docs/reviews/phase-0a.md` |
| A4b | Fix QA findings F1 and F3 to F12 | cv-engineer, app-engineer | accepted | F4 to F11 fixed. F1 and F3 partly |
| A4c | QA re-check of the fixes | qa-reviewer | accepted | Publishing: accept. Real matches: not yet. A bystander in the owner's colour top can still be saved as the owner |
| A4d | F1 redesign: compare people with each other, not with a fixed limit. Correct finished runs | cv-engineer, app-engineer | accepted | cv-engineer's 120 clips: 1436 -> 38 wrong rows. Correction tool checked in a browser by the orchestrator |
| A4e | QA check of A4d | qa-reviewer | accepted | Publishing: accept. Real matches: accept with conditions (wear a colour nobody nearby wears, check the replay, numbers provisional). Known gaps listed below |
| A5 | Push to a public GitHub repo (owner asked 2026-12-29). First: scan every commit for video, weights, `data/`, secrets, personal paths and email addresses | orchestrator | accepted | Published to `1-apex/badminton-analyzer` after a clean scan |

Known gaps from A4e, open:
- An identical look-alike never seen beside the owner was silently followed in 2 of 10 clips.
- With shoulders and hips unreadable and nobody else detected, a swap at the same spot is kept without a time limit (artificial case).
- Two bystanders dressed much like the owner: tracking mostly refuses to answer (36 of 240 samples labelled with 4 prompts).
- A full gallery (16 looks) can ignore newcomers.
- 6 silent rows with the owner placed up to 2.13 m wrong.
- All clips use the same two cutout people. Nothing is tested on real footage.

Done when: one command opens the app, and a video goes from open to calibrated to live tracking to a saved track, with pause, stop and resume working.

Not in A: rally tagging, verdicts, findings. The app must say its numbers are provisional until Phase 0 accuracy is measured.

### Contract

Coordinates
- Pixels: full-size frame after rotation is applied. Origin top-left.
- Court metres: `x` 0 to 6.10 left to right, `y` 0 (near baseline) to 13.40 (far baseline), as seen from the camera. Net at y = 6.70. Lines are measured to their outer edges.
- `t`: seconds from the first frame, from real PTS.

`src/schemas/live.py` (pydantic v2; owner cv-engineer)
- `VideoInfo`: id, name, path, width, height, duration_s, codec, avg_fps, is_vfr, rotation, is_demo
- `CourtPointDef`: id, label, instruction, x, y
- `CalibrationPoint`: point_id, px, py
- `CalibrationResult`: ok, homography (3x3 pixel to court, or null), lines (list of {name, points: [[px, py], ...]}), rms_error_m, max_error_m, held_out_error_m (null when only 4 points), warnings
- `RunConfig`: start_s, end_s (null = end of video), sample_fps, model (`fast` | `balanced`), backend (`auto` | `onnxruntime` | `openvino_cpu` | `openvino_gpu`)
- `IdentityClick`: t, px, py
- `Person`: box [x1, y1, x2, y2], keypoints [[px, py, score] x 26], role (`me` | `opponent` | `other`), foot_px, court_xy (null if unknown), airborne
- `LiveStats`: processed_frames, total_frames, process_fps, eta_s, me_tracked_pct, me_distance_m, me_speed_mps, decode_ms, detect_ms, pose_ms
- `LiveFrame`: run_id, seq, t, people, stats, gap_reason (null when the owner is tracked), needs_identity (true while the engine thinks the players swapped and is waiting for a click)
- `RunState`: id, video_id, status (`loading_models` | `running` | `paused` | `stopped` | `done` | `failed`), config, message, error, stats, backend_used
- `RunResult`: run_id, points [{t, x, y, airborne}] for the owner, gaps [{start_s, end_s, reason}], distance_m, tracked_pct, heatmap (rows of counts, 0.5 m cells, row 0 at y = 0)

`src/extract/engine.py`
- `probe(path) -> VideoInfo`
- `read_frame(path, t) -> tuple[bytes, float]` (JPEG, actual t)
- `court_points() -> list[CourtPointDef]`
- `calibrate(points, width, height) -> CalibrationResult`
- `class LiveRun(run_id, video, calibration, config, identity, out_dir, on_frame, on_state)` with `start()`, `pause()`, `resume()`, `stop()`, `set_identity(click)`, `state`. Runs on its own thread. `on_frame(LiveFrame, jpeg: bytes)`; `on_state(RunState)`
- `load_result(out_dir) -> RunResult`; `apply_correction(out_dir, wrong_from, wrong_to=None) -> RunResult`; `saved_stats(out_dir, stats) -> LiveStats`

HTTP (served on 127.0.0.1:8765)
- `GET /api/videos`; `POST /api/videos/open` {path}; `POST /api/videos/upload?name=` raw streamed body
- `GET /api/videos/{id}/frame?t=` JPEG, header `X-Frame-Time`
- `GET /api/court/points`; `POST` and `GET /api/videos/{id}/calibration`
- `POST /api/videos/{id}/runs` {config, identity}; `GET /api/runs`; `GET /api/runs/{id}`; `POST /api/runs/{id}/pause`, `/resume`, `/stop`, `/identity`; `GET /api/runs/{id}/result`; `GET /api/runs/{id}/calibration`; `POST /api/runs/{id}/correction` {from_s, to_s} (no to_s = to the end)
- Additions: `GET /api/runs/{id}/heatmap`; calibration `POST` takes {points, confirmed}, and `POST`/`GET` return {points, result, confirmed}; `LiveRun` takes the full list of identity clicks; `POST /api/videos/browse` opens the Windows file picker and registers the chosen file in place
- `WS /api/runs/{id}/live`: text messages are RunState JSON. Binary messages are a 4-byte big-endian header length, LiveFrame JSON, then the JPEG. Newest frame wins: a slow browser never slows processing.

## Phase 0: Feasibility

Question: does this footage, on this laptop, give positions good enough to build on?

| # | Task | Owner | Needs the owner | Status | Evidence |
|---|---|---|---|---|---|
| 0.1 | Project setup: `pyproject.toml`, Python 3.11, ruff, pytest, `.gitignore`; prove `data/` and weights cannot be committed | cv-engineer | Approve installs | todo | |
| 0.2 | Probe the video: codec, resolution, rotation, duration, PTS gaps, camera drift across the whole file | cv-engineer | Provide the video | todo | |
| 0.3 | Calibration click tool, homography, lens distortion check, error on held-out court points | cv-engineer | Pick 2 min, click points, approve the overlay | todo | |
| 0.4 | Mark rally start/end and which player is the owner, in the 2 min segment | cv-engineer | Mark the rallies | todo | |
| 0.5 | Label tool; collect foot positions BEFORE any model output is shown | cv-engineer | Label about 60 frames | todo | |
| 0.6 | Benchmark detector x pose size x backend x sampling rate | cv-engineer | | todo | |
| 0.7 | Tracking, court filter, airborne flag, overlay video with minimap | cv-engineer | Watch it, note identity errors | todo | |
| 0.8 | Evaluation report against the targets | cv-engineer | | todo | |
| 0.9 | Independent check: recompute the headline numbers from raw labels and tracks | qa-reviewer | | todo | |

Order: 0.1, 0.2, 0.3, then 0.4 and 0.5, then 0.6, 0.7, 0.8, 0.9. One agent owns nearly all the files, so this runs in sequence.

### Gates (unchanged from the brief)

| Measure | Target |
|---|---|
| Rally frames with the owner correctly tracked | at least 95% |
| Median position error, near | under 0.3 m |
| Median position error, far | under 0.5 m |
| Full match processing | under 8 h |

### Also reported, not gates

- 90th percentile error near and far, and bootstrap intervals on every error figure
- Reprojection error on held-out court points (labels share the homography, so they cannot reveal calibration error)
- False distance: metres per second reported while a player stands still. This decides whether distance and speed metrics are usable
- Share of far-end frames where the net or the near player hides the feet

### Outcomes

1. **Pass:** go to Phase 1.
2. **Footage fails:** a specific cause (height, angle, blur, cropping, occlusion) explains the misses. Deliver a recording checklist and rerun on a new video.
3. **Approach fails:** misses persist on clear, visible, unoccluded frames. Stop and rethink before building.

## Phase 1: Extraction pipeline

| # | Task | Owner | Status |
|---|---|---|---|
| 1.1 | Shared schemas for video, calibration, tracks, gaps | cv-engineer | todo |
| 1.2 | Extraction interface and resumable chunked runner with progress and time remaining | cv-engineer | todo |
| 1.3 | Identity stretches and end changes | cv-engineer | todo |
| 1.4 | Per-video quality report | cv-engineer | todo |
| 1.5 | Kill-and-resume test, full unattended match | qa-reviewer | todo |

Done when: a full match runs unattended, survives kill and resume, and meets the Phase 0 targets on usable footage.

## Phase 2: Tagging and metrics

| # | Task | Owner | Status |
|---|---|---|---|
| 2.1 | Schemas for rallies, tags and metrics | analytics-engineer | todo |
| 2.2 | Metric definitions in `docs/metrics.md` | analytics-engineer | todo |
| 2.3 | Synthetic generator with known truth, realistic noise and a no-fade case | analytics-engineer | todo |
| 2.4 | The eight metrics | analytics-engineer | todo |
| 2.5 | Calibration, identity and tagging UI | app-engineer | todo |
| 2.6 | Independent metric check and timed tagging run | qa-reviewer | todo |

Done when: metrics recover synthetic truth within documented tolerances, and a match is tagged in under 10 minutes.

## Phase 3: Report

| # | Task | Owner | Status |
|---|---|---|---|
| 3.1 | Findings engine: rules, sample minimums, bootstrap intervals, confidence | analytics-engineer | todo |
| 3.2 | Clip cutting and one-page report | app-engineer | todo |
| 3.3 | Try to make it produce a false finding | qa-reviewer | todo |

Done when: every claim can be checked in one click.

## Phase 4: Progress over time

| # | Task | Owner | Status |
|---|---|---|---|
| 4.1 | Match comparison with fairness warnings | analytics-engineer | todo |
| 4.2 | Progress view and focus check | app-engineer | todo |
| 4.3 | Independent check | qa-reviewer | todo |
