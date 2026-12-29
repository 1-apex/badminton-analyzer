# DECISIONS

Status: `proposed` until the owner approves Phase 0, then `accepted`.

| # | Date | Decision | Why | Status |
|---|---|---|---|---|
| 1 | 2026-12-28 | Agents never open footage images; the owner does visual checks | Reading an image sends it to the model provider, which breaks "video stays on this machine" | proposed |
| 2 | 2026-12-28 | Use a 26-keypoint pose model (Halpe26, with heels and toes) instead of ankles only | Ankles sit above the floor, so projecting them biases position, most at the far end. Ankles remain the fallback | proposed |
| 3 | 2026-12-28 | Label both players in Phase 0 | A 2 minute segment probably shows the owner at one end only, but error is needed at both | proposed |
| 4 | 2026-12-28 | About 60 labelled frames, 30 per end, chosen at random from rally frames and labelled before model output is shown | The brief says about 50. 90th percentiles on 25 samples are very weak, and seeing predictions biases clicks | proposed |
| 5 | 2026-12-28 | Check calibration on held-out court points | Labels and predictions share one homography, so labels cannot reveal its error | proposed |
| 6 | 2026-12-28 | Report false distance while standing still | Position error can pass while jitter still ruins distance and speed | proposed |
| 7 | 2026-12-28 | Keep original PTS in a sidecar when normalizing | A constant frame rate copy alone loses real timing | proposed |
| 8 | 2026-12-28 | Use the native `openvino` package, not `onnxruntime-openvino` | rtmlib has its own OpenVINO backend. `onnxruntime-openvino` is at 1.24.1 against 1.32.0 for `onnxruntime`, and the two provide the same module | proposed |
| 9 | 2026-12-28 | `cv-engineer` builds the small Phase 0 click tools with OpenCV windows | Replaced by the live app (10) | superseded |
| 10 | 2026-12-29 | Build the live app before the accuracy study | Owner asked for a real UI that processes while they watch. Accuracy targets are unchanged and still gate Phase 1 | accepted |
| 11 | 2026-12-29 | Use PyAV instead of an installed ffmpeg for now | It bundles the ffmpeg libraries, gives real PTS, and avoids a system-wide install. Supersedes the ffmpeg install until clip cutting needs it | accepted |
| 12 | 2026-12-29 | Identity by court side: the click sets which side the owner is on, until the next click | Singles players stay on their own side in a rally, so this is sturdier than appearance tracking. Two people on one side, or none, is a gap | accepted |
| 13 | 2026-12-29 | The engine computes live distance and speed itself, labelled provisional | Real metrics still belong in `src/analyze/` in Phase 2 | accepted |
| 14 | 2026-12-29 | Test on a generated demo video with known positions, not the owner's footage | Keeps footage private and gives exact truth to test against | accepted |
| 15 | 2026-12-29 | Compare clothing colour with the identity click. If the person on the owner's side looks more like the opponent, record a gap and ask for a click. Never switch automatically | On the demo, decision 12 alone labelled the opponent as the owner for 2 s after an end change, silently. Similar shirts defeat this check, and the app must say so | accepted |
| 16 | 2026-12-29 | `auto` backend normally means the Iris Xe through OpenVINO | Measured on this laptop: fast model 15.2 samples/s on GPU, 9.7 on OpenVINO CPU, 3.0 on ONNX Runtime. Short runs, so rough | accepted |
| 17 | 2026-12-29 | Identity is relative: the owner must match better than anyone else in view, judged against the owner's own variation in that video. Unclear means a gap and a question | A fixed limit let a bystander in the same colour top be saved as the owner without warning. Gaps are better than someone else's movement | accepted |

## Dependencies and licenses

Checked 2026-12-28. Versions are pinned in task 0.1.

| Item | Latest seen | License | Notes |
|---|---|---|---|
| rtmlib | 0.0.16 | Apache-2.0 | Python >= 3.10. Pulls in both `opencv-python` and `opencv-contrib-python`; check for conflicts |
| onnxruntime | 1.32.0 | MIT | Python >= 3.11 |
| openvino | 2026.5.1 | Apache-2.0 | Python >= 3.11. rtmlib's README asks for its `libs` folder on PATH on Windows |
| MMPose / RTMPose code | n/a | Apache-2.0 | |
| ffmpeg | not installed | LGPL or GPL, depends on the build | Record the exact build when installed |

### Demo video pictures

Only used to generate the local demo clip; not committed.

| Picture | License | Source |
|---|---|---|
| Clown cutout | CC0 | Wikimedia Commons, `Clown-Cutout.png` |
| Walking woman | Public Domain Mark (the uploader's claim) | Flickr, linked in `src/extract/demo.py` |

### Model weights

| Model | License | Status |
|---|---|---|
| RTMPose Halpe26 (s, m, x) | **Not stated for the weights** | rtmlib warns that some weights were trained on non-commercial datasets. Personal use only until checked in 0.6 |
| YOLOX person detectors (HumanArt + COCO) | **Not stated for the weights** | Same |

## Open checks

- Does rtmlib's `PoseTracker` give stable track IDs, or is a separate tracker needed? (0.7)

## Assumptions awaiting the owner

| Topic | Default in use |
|---|---|
| How points are usually lost | Unknown; let the data rank it |
| "Optimize my energy" | Less wasted movement and less fade late in the match |
| Heart rate data | None |
| When the report is read | Next day |
