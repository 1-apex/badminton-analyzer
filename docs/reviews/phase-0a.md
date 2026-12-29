# Phase 0A review: live app (tasks A4, A4c and the third check)

## Third check, 2026-12-29: identity redesign and correction tool

Generated videos only, browser page not driven. "Real models" means the real detector and pose
models on drawn scenes with photo cutouts. My scenes and scoring, not cv-engineer's. A wrong row
was judged against ground truth: "another person" or "the owner at a wrong position".

### Verdicts

**(a) Publishing the code: accepted.** 105 files git would add: no video, weights, images, data,
secrets, home paths, account or machine name. One test email-like string
(`tests/api/test_security.py:15`). Lock files point only at public registries. Commit email is a
noreply address. There is no `LICENSE` file (README says none is chosen), and `.claude/`,
`CLAUDE.md` and `PLAN.md` would be public.

**(b) Provisional use on the owner's real matches: accepted, with conditions.** F1 as reported is
fixed: I found no case where a bystander in different clothing was saved as the owner while their
clothing was readable. Conditions: wear a colour nobody nearby wears, look through the replay and
use "that was not me", and treat distance and position as provisional. Nothing here measures
accuracy on real footage.

### Another person saved as the owner

| Set (real models) | Clips | Wrong rows |
|---|---|---|
| My 23 clips from A4c, rerun unchanged (several recolours, one or three bystanders, missed detections, coach) | 23 | 0 |
| Leave, cross, moving cross, coach beside, leave and return, parade; same and different top | 12 near | 0 |
| The same at the far end | 12 far | 15, see below |
| Same legs and other top, similar in both, two bystanders, lighting drift, opponent dressed like the bystander | 22 | 0 |
| Other kit colours, bystander 0.85 and 1.12 size, noise 8 and 12, shorter lens, far end | 34 | 0 |
| Torso or all keypoints hidden, owner missed, both unreadable while crossing | 18 | 0 |
| Identical clothing, near and far | 10 | 262 in 2 clips |
| Unreadable clothing, unseen person "appears" as the owner stops being detected | 3 | 540 |

- The 15 far rows are frames where two overlapping people's boxes blend. The saved position is 0.03
  to 0.51 m from the owner's true position, so they are not a takeover. They are not flagged.
- **Identical look-alike (declared limit).** 111 rows when the owner leaves and the look-alike walks
  on later, 151 when the owner returns afterwards, silently. When seen beside the owner it does not
  transfer, but the owner then goes largely unlabelled (25 to 100 of 101 to 240 samples). README
  states the risk under Limits. Its "a shirt of the same colour is enough" is now more pessimistic
  than my results.
- **Continuity rule (low).** With shoulders and hips unreadable on the bystander, and the bystander
  placed 0.9 m from the owner from off court in one step at the moment the owner's detections stop,
  the bystander is saved as the owner for 18 s with no gap and no time limit, also with different
  legs (no thigh or shin look is read without hips). The step is artificial. When the same person
  walks up and is seen doing so, or their torso becomes readable at 8 s: 0 wrong rows.

### Owner at a wrong position

19 rows, over 1.0 m out near or 1.5 m far, maximum 2.13 m. 13 are flagged airborne and so add no
distance. **6 are silent** (3 beside a coach at 1.1 to 2.1 m, 3 on a far shorter-lens clip at about
1.7 m). Effect on distance in the affected clips: none near; 25.6 m against 27.0 m on the worst far
clip.

### Coverage cost (fails safe, but real)

- Two bystanders similar to the owner but not identical: 0 of 165 samples labelled without answering;
  36 of 240 with 4 prompts answered truthfully, 0 wrong. The run is close to unusable in that case.
- A coach standing near: 82 to 90% labelled. Shorter lens, far end, moving cross: 71%.
- Whole torso hidden: no loss when alone; with a coach nearby the owner was unlabelled from then on.
- One random torso joint hidden in bursts (up to 90%), or legs in 50%: 0% unlabelled, 0 wrong.
- Demo: 93.0% right, 0 wrong, 7.0% unlabelled, 1 pause; near error median 0.19 m, far 0.48 m;
  distance 33.4 m against 43.5 m true. The claimed "4.5% and 3 pauses" did not reproduce in my run.

The limits were tuned on the two cutouts the tests use. My colours, sizes and noise are variations of
the same two photos, so build, fabric, shadow and motion blur are untested.

### Gallery, corrections, restart

- No crash: 20,000 random samples against the gallery alone and a 1,200-sample run with a full
  gallery and changing clothes; 0 wrong rows.
- **New, low: a full gallery can ignore newcomers.** With 16 established looks, two later people
  seen together evict each other every sample and never count as rivals (100 sightings each, 0
  usable). Reproduce: fill `Gallery` with 16 looks seen 10 times, then `see([a, b])` 100 times.
  Expected: both become usable. Actual: neither does.
- Corrections passed: interval with both ends, overlapping, open-ended, done and stopped runs, 409
  while running, reversed interval refused, survives restart, later rows kept, continuing a stopped
  run asks first. New tests: `tests/integration/test_corrections.py`. F3 is fixed.
- F12 fixed: killed at about 35, 137 and 260 samples, the shown processed count, tracked % and
  distance equalled the files on disk after restart, no duplicate rows; same after a correction,
  restart and continue.
- F5: the run list now says "Ended early at" (read in code, not seen in a browser).

### Tests and lint

`pytest -m "not slow"`: 209 passed, 2 deselected. `pytest -m slow`: 2 passed. `ruff check` and
`ruff format --check`: clean. `npm run lint`, `tsc --noEmit`: clean. `npm test`: 34 passed. No
strict xfail remains; the two I had set now pass with their assertions unchanged where I compared
them. `web/dist` and `data/` in the project were not touched.

## Earlier reviews, kept as history

## Re-check (A4c), 2026-12-29

Same rules as the first review: generated videos only, browser page not driven. "Real models" means
the real detector and pose models on drawn scenes with photo cutouts.

### Verdict

**Use on real matches as a provisional tool: not accepted.** F1 is much better but not fixed. A
bystander who wears the same white top as the owner, with different legs, is still saved as the
owner with no warning, including when seen beside the owner. Until then, a result is only safe to
read if nobody else dressed like the owner came onto or near the owner's half.

**Publishing the code: accepted.** No video, weights, images, data, secrets, home paths or personal
email in the 97 files git would add. Lock files point only at public registries. The commit email is
a noreply address. There is still no `LICENSE` file, and `.claude/`, `CLAUDE.md` and `PLAN.md` would
be public.

### F1 (high): still open

Real models. "Same top" is the owner's photo with only the legs recoloured (clothing signature
0.14 to 0.19 from the owner; the owner against themselves is 0.01; the app accepts up to 0.30).
"Different" is the opponent's cutout recoloured, or the owner darkened.

| Scenario | Same top: wrong owner rows | Different kit: wrong owner rows |
|---|---|---|
| Owner leaves, bystander walks on 6 s later (first repro) | 111 (also 111 for the second recolour) | 0 |
| Bystander crosses in front of a standing owner | 26 | 0 |
| Bystander crosses a moving owner repeatedly | 198 (only 31 of 240 samples right) | 0 |
| Bystander stands mid-half all match, owner moves round them | 39 | 0 |
| Owner leaves and returns, bystander stays | 151 | 0 |
| Several people walk through while the owner is away | 11 | not run separately |
| Bystander stands at the side all match | 0 | 0 |
| Bystander beside the owner, then owner leaves (and returns) | 0 | 0 |
| Owner walks off as bystander walks in at the same spot | 0 | 0 |
| Owner undetected 0.4, 1 or 3 s beside a bystander (second repro, detection removed) | 0 | not run |
| No bystander | 0 | n/a |

Steps: `WAYPOINTS` of `extract.demo` replaced with the paths above, 24 s, first click only.
**Expected:** gaps or a prompt. **Actual:** run "Finished", `clothing_too_alike` false.

The declared limit ("a look-alike in the owner's colours who was never seen beside the owner") does
not cover the crossing and mid-half cases, where the bystander was in view beside the owner. A
shirt in common is ordinary in a badminton hall. An identical bystander who was never beside the
owner also gave 111 rows; that one is the declared limit. The README says people walking onto the
court "can still cause gaps"; it should say they can also be recorded as you.

Test: `test_same_shirt_bystander_does_not_take_over_after_you_leave` (strict xfail, scripted
detector, painted kit).

### Cost of the fix

60 s of normal play, real models, no bystander. Torso keypoints were made uncertain in bursts to
stand for hidden body parts (one of the four torso joints at a time, mean burst 0.5 s).

| Share of samples with a hidden torso joint | Unlabelled, before | Unlabelled, now | Wrong | Prompts |
|---|---|---|---|---|
| 0% | 0.0% | 0.0% | 0 | 0 |
| 10% | 0.0% | 3.2% | 0 | 0 |
| 25% | 0.0% | 13.8% | 0 | 0 |
| 50% | 0.0% | 30.7% | 0 | 0 |

Hidden knees and ankles (25%) cost nothing. The demo is unchanged: 93.0%, 0 wrong. My 30.7% agrees
with the builders' 29%. No false pauses were seen. With a bystander crossing a standing owner, 35%
of samples were unlabelled and the app had to ask for a click.

Judgement: acceptable for a provisional tool, because a gap is better than a wrong row and gaps are
shown with a reason and a tracked percentage. It is not evidence that the 95% target can be met: at
a 25% hidden share it already cannot. How often real footage hides a torso joint is unknown. The
README does not mention that partly hidden players cause gaps.

### Other findings

| Item | Result |
|---|---|
| F2 | Unchanged, documented limit |
| F3 | **Partly fixed.** Correcting while running or paused withdraws the rows; stats, heatmap, saved rows and result agree, also after a restart, and "from 4.0 s" keeps the 40 earlier rows. But a correction made while paused is only applied on resume: after **Stop**, or a server kill, the result and restart still show all 100 wrong rows until Continue (`test_correction_made_while_paused_survives_stop`, strict xfail). A finished run cannot be corrected at all (409) |
| F4 | Fixed. The fingerprint reads three chunks, so a change elsewhere in a same-size file would pass |
| F5 | Accepted per the decision: `done`, `ended_early_at_s`, a clear message, `total_frames` kept; live and result pages say so. The test now asserts this. Left over: the run list on the Video screen still says "Finished" (with "n of m frames") |
| F6, F7, F8 | Fixed |
| F9 | Fixed in the app and README. `PLAN.md` still says "14% short" |
| F10 | Improved. Over 6 camera positions, a wrong fourth point was accepted with more than 0.5 m error in 572 cases; the new camera warning appeared on 427 (75%), the other 25% show only the generic warning. False alarms on correct clicks: none with exact clicks; with 5 px noise up to 2%, and 20% for one point set from a distant zoomed camera |
| F11 | Fixed: the slow test now checks every sample is the owner |
| F12 | Empty-floor click now pauses and asks. Still open: after a kill the run shows 168 processed with 101 on disk; other `localhost` ports are accepted; no `LICENSE` |

### Commands

| Check | Result |
|---|---|
| Fresh copy: `uv sync`, `npm install`, `npm run build`, `npm run lint`, `npm test` | all pass, 23 web tests |
| `uv run pytest -m "not slow"` | 184 passed, 2 deselected, 2 xfailed (with this review's tests) |
| `uv run pytest -m slow` (demo and hard-kill tests) | 2 passed |
| `uv run ruff check .`, `uv run ruff format --check .` | clean |

Not verified: real footage, the page in a browser (including the correction and early-end screens),
laptop sleep, long matches, real phone files.

## First review (A4), kept as history

The line numbers, counts and `xfail` list below describe the code as it was then.

Reviewed 2026-12-29 on the target laptop, with generated videos only. No real footage was used.
The browser page was not driven; the app was exercised through its HTTP and WebSocket API.

### Verdict

**Reject for use on real matches** until F1 is fixed. The app can save another person's movement
as the owner's, with no warning, and this was reproduced with the real pose models.

**Publishing the code:** no video, weights, data, secrets, home paths or personal email were found
in the files git would add. Fix F6 first, so that a later commit cannot pick up a video.

Everything else the builders claimed about the demo, pause, stop, kill and continue held up.

### Findings, by severity

### F1 (high): a bystander is silently saved as the owner

`SideTracker.select` (`src/extract/tracking.py`) accepts whoever is left on the owner's half if
they are within `1 m + 7 m/s x time` of the last position, and accepts any lone person once 2 s
have passed. The clothing check only flags someone who looks like the *opponent*, so a third set
of clothes is never questioned. "On court" includes a 1 m margin, so a neighbouring player can
qualify.

Steps and results:

1. Real models. A generated 20 s clip: the owner steps off the court at about 7.5 s, a third
   person (different clothing colours) walks onto that half at about 13 s.
   **Expected:** a gap, or a request to click. **Actual:** 72 of 146 owner rows are the third
   person (12.8 s to 19.9 s), run "Finished", no warning, no prompt.
2. Scripted detector, same situation:
   `test_third_person_on_your_half_after_you_left_is_not_labelled_you`: 40 wrong rows.
3. Scripted detector. A third person stands 2 m beside the owner and the owner is missed for
   0.4 s. **Actual:** the track moves to the bystander and stays there after the owner is detected
   again (64 of 64 later rows), no warning.
   Test: `test_missed_detection_does_not_hand_the_track_to_a_bystander`.

A third person dressed like the opponent was caught (0 wrong rows, prompt raised).

### F2 (medium, documented limit): similar kit, change of ends is not caught

Scripted detector, players swap at 6 s. Identical navy kit, white/black against light grey/black,
and red/black against red/white each saved 60 rows of the opponent as the owner, with no pause.
The "dressed too alike" warning was shown in all three, so it is announced, but the saved path,
distance and "tracked %" are still wrong. Five other pairs tried were caught with no wrong rows.
The owner should read the warning as "this result may be the opponent's".

### F3 (medium): correcting a wrong pick does not withdraw the wrong rows

"I changed ends / wrong person" applies from the click onward. Steps: click the opponent at 0 s,
click yourself at 6 s on a 12 s clip. **Actual:** 60 opponent rows stay in the saved result as the
owner's, and nothing on the result page says so. **Expected:** withdraw them, or offer to, or say
that the earlier part is still counted.

### F4 (medium): continue accepts a different video saved under the same name

Stop a run, overwrite the file at the same path, press Continue. **Actual:** 200, the run finishes
and one result mixes rows from two videos, using the old calibration. **Expected:** refused.
`RunManager.resume` only checks that a file exists.

### F5 (medium): a truncated video is reported as "Finished"

An MP4 with its index at the front, cut to half its size, reports 15.0 s. The run processes 70
samples (6.9 s), ends `done` / "Finished", and `total_frames` is rewritten from 150 to 70.
**Expected:** failed, or a clear message that the video ended early. A file with a corrupt middle
does fail with a message, and keeps the partial result.

### F6 (medium, before further commits): `.gitignore` misses accepted video types

The app accepts `.webm .m4v .mts .m2ts .3gp`; none is ignored (`git check-ignore` confirms). `.ts`
is also accepted but cannot be ignored by extension because of TypeScript. Images (`.jpg`, `.png`,
possible screenshots of footage) and `.parquet` outside `data/` are not ignored either.

### F7 (low): the lint gate is not clean

`uv run ruff check .` fails: unsorted imports in `tests/api/test_videos.py`.
`uv run ruff format --check .` would reformat `tests/api/test_videos.py` and
`tests/api/test_security.py`.

### F8 (low): mixed-slash network paths pass the network check

`POST /api/videos/open` refuses `\\host\share` and `//host/share`, but `\/host\share\a.mp4` and
`/\host\share\a.mp4` reach the file system as network paths. Only a page or program on this
machine can send this.

### F9 (low): distance reads low, and the app does not say which way

Demo, full run: 33.4 m reported against 43.5 m true over the same samples (23% short). Against
true movement in tracked stretches only: 37.7 m (11% short). The plan's "14% short" does not match
either. The app says "provisional", not that distance is a known under-count.

### F10 (low): four-point calibration cannot catch a wrong point

Clicking the wrong court intersection for one of 4 points was accepted in 34 of 72 cases, 26 of
them with more than 0.5 m floor error and only the generic "cannot be checked" warning. With 6 or
8 points no such silent large error was seen. All wrong label orders among the clicked points were
rejected (163 tried). Consider asking for at least 5 points.

### F11 (low): gaps in the builders' tests

- `tests/extract/test_demo_slow.py` checks tracked % and median error but not that the tracked
  person is the owner.
- The API tests use a fake engine only.
- No test has a third person on the owner's court.

No weakened tests or hardcoded results were found in what was read.

### F12 (notes)

- After a hard kill, the run shows up to about 100 more processed samples than are on disk until
  it is continued. No data is lost or duplicated.
- A first click on empty floor is accepted and the whole segment runs as one gap. The reason is
  shown, but there is no prompt.
- Any page served from `localhost` on another port passes the origin check.
- There is no `LICENSE` file. `.claude/`, `CLAUDE.md` and `PLAN.md` would be published.

### Verified

| Check | Result |
|---|---|
| README steps on a clean copy (`uv sync`, `npm install`, `npm run build`, `uv run badminton`) | Work as written |
| `uv run pytest -m "not slow"` / `-m slow` (before this review's tests) | 137 passed / 1 passed |
| Web lint / vitest / build | clean / 23 passed / built |
| Demo generation twice | Identical video and truth files |
| Demo through the app, scored from Parquet and `truth.json` | 372 of 400 right (93.0%), 0 wrong; owner median/p90 near 0.194/0.233 m (n=320), far 0.482/0.578 m (n=40) |
| Three hard kills mid-run, one while paused at the end change, one after the click | 400 samples, none missing or duplicated, same positions as an uninterrupted run, clicks kept |
| Pause, stop, continue | Holds; no lost or duplicated samples |
| 4 min 1080p HEVC, variable frame rate, first timestamp not zero, non-English path with spaces | 2400 rows; `t` equals the real frame time; 0 wrong; median error 0.205 m |
| Server memory on that run, with a slow WebSocket client for part of it | Flat: about 1090 MB private from 150 to 2244 samples |
| Rotated (90 degree) file | 149 of 150 tracked, median error 0.198 m |
| Moving or deleting the video mid-run | Windows refuses; after stop, continue reports it missing |
| Junk, empty and index-less files | Rejected with a message |
| Foreign or rebinding `Host` and `Origin`, HTTP and WebSocket; `browse` and `open` cross-site | Refused |
| Upload names with traversal, drive letters, device names | Stay in `data/raw` |
| Listening address | 127.0.0.1 only |
| Wording | No "late", energy or calories; live and result pages say provisional |

The far-end figure rests on 40 samples (4 s) and is only just under the 0.5 m target. All of these
are demo numbers and say nothing about real footage.

### Not verified

- Anything on real footage: accuracy, airborne flag, clothing check, similar kits, real occlusion.
- The page in a browser: layout, clicking, the end-change prompt, the native file window.
- First-run model download and backend measurement (both were already cached).
- Laptop sleep, power loss, a full disk, Ctrl+C shutdown, a match of an hour or more.
- A real phone's HEVC, rotation and variable frame rate files.

### Tests added in `tests/integration/`

`uv run pytest tests/integration` gave 11 passed and 7 expected failures. The expected failures
are strict `xfail` markers for F1, F4, F5, F6 and F8: each will fail the suite once its defect is
fixed, so that the marker gets removed. `test_demo_kill_resume.py` is marked `slow` (about 100 s).
