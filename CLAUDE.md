# Badminton Movement Analyzer: project rules

Local, single-user tool that analyzes videos of the owner's own SINGLES matches from one fixed phone.
It answers: **what cost me the most in this match, and what should I work on next?**
Output is one report page per match: Verdict, Proof (clips), Fade, Next session.

Current status is in `PLAN.md`. Decisions and licenses are in `DECISIONS.md`.

## Roles

- The main session is the orchestrator. It plans, briefs, reviews and decides. It edits only `CLAUDE.md`, `PLAN.md`, `DECISIONS.md` and `.claude/agents/`.
- All code, tests, scripts, config and other docs are written by the four Sonnet subagents:

| Agent | Owns |
|---|---|
| `cv-engineer` | `src/extract/`, `tests/extract/` |
| `analytics-engineer` | `src/analyze/`, `tests/analyze/`, `docs/metrics.md` |
| `app-engineer` | `src/api/`, `web/`, `tests/api/` |
| `qa-reviewer` | `tests/integration/`, `docs/reviews/`; never fixes application code |

- Unowned shared files (`src/schemas/`, `pyproject.toml`, `.gitignore`, `README.md`) change only when a brief assigns them to one agent.
- Parallel work only when files do not overlap.
- Stop at the end of every phase, show evidence, and wait for the owner's go-ahead.

## Hard constraints

- Windows 11, i5-1235U, 16 GB RAM, Iris Xe. No NVIDIA, no CUDA. Overnight processing is fine.
- Never load a full video into RAM. Stream frames. Processing resumes after a crash or sleep.
- Video stays on this machine. No uploads, cloud calls or paid services.
- **Agents must not open video frames, clips, screenshots of footage, or overlay images.** Reading an image sends it to the model provider. Work from numbers and logs; the owner does the visual checks. Only the owner can lift this, in chat.
- Never commit video, model weights, or anything in `data/`.
- Real timestamps (PTS) always. Never `frame_index / fps` on the raw file.
- Out of scope for the MVP, including scaffolding: doubles, chat coach, technique scoring, 3D replay, smash speed, mobile app, cloud, login, line calls, automatic scoring, shuttle tracking, shot types.

## Architecture

- **extract** (slow, once): video -> normalized video -> detections and pose -> tracks in court metres -> Parquet
- **analyze** (fast, rerun freely): Parquet + tags -> metrics -> findings -> report
- Changing a metric never requires reprocessing video. `analyze` never imports from `extract`.
- Extraction sits behind an interface so it could later run on a GPU machine.
- Shared data shapes live in `src/schemas/` and are defined before the code that uses them.

## Domain rules

- Court 13.40 x 6.10 m. Singles width 5.18 m. Short service line 1.98 m from the net.
- Position = floor contact point, projected through the homography. Valid only on the floor: likely airborne frames are flagged and never counted as distance.
- Keep only people whose feet are on the owner's court, plus a margin.
- The owner identifies themself by click, once per stretch of play. Never assume the owner is the near player.
- A lost or swapped track is marked as a gap. Never guess silently, never interpolate without a flag.
- Position error is larger at the far end. Measure near and far separately, compare fade within the same end where possible, and lower confidence when ends differ.
- Scoring format is configurable, never hardcoded.

## Honesty rules

- Say "slow recovery", never "wrong movement" or "late to the shuttle". Say "movement", never "energy used" or "calories".
- Findings are associations, not causes. Each carries claim, numbers, sample size, confidence and clip timestamps.
- "Not enough evidence for a clear verdict in this match." is a valid result. Never pad the report.
- Targets are never lowered quietly. A miss is reported as a miss.

## Code standards

- Python 3.11 with uv. pytest, ruff, type hints on public functions.
- Never weaken a test, hardcode an expected value, swallow an error, or fake output.
- "Done" means the command was run and its real output is in the report.
