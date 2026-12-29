"""Run the engine on the demo and compare with its truth: ``python -m extract.evaluate``.

Errors are reported separately for a player on the near and on the far half, with sample
sizes. These are demo numbers: an optimistic bound, not accuracy on real footage.
"""

import argparse
import json
import shutil
import time
from pathlib import Path

import numpy as np

from extract.engine import LiveRun, calibrate, load_result, probe
from extract.motion import Odometer
from extract.store import read_rows
from schemas.live import CalibrationPoint, IdentityClick, RunConfig

# a calibration a careful user could give: eight well spread points
POINT_IDS = [
    "near_left_corner",
    "near_right_corner",
    "far_left_corner",
    "far_right_corner",
    "near_centre_short",
    "far_centre_short",
    "near_left_singles_short",
    "far_right_singles_short",
]


def clicks_and_calibration(
    demo_dir: Path,
) -> tuple[dict, list[CalibrationPoint], list[IdentityClick]]:
    truth = json.loads((demo_dir / "truth.json").read_text(encoding="utf-8"))
    points = []
    for point_id in POINT_IDS:
        px, py = truth["court_points"][point_id]
        points.append(CalibrationPoint(point_id=point_id, px=px, py=py))
    return truth, points, [IdentityClick(**c) for c in truth["clicks"]]


def _stats(errors: list[float]) -> str:
    if not errors:
        return "n=0"
    return (
        f"n={len(errors)}  median={np.median(errors):.3f} m  "
        f"p90={np.percentile(errors, 90):.3f} m  max={max(errors):.3f} m"
    )


def report(run_dir: Path, truth: dict) -> None:
    fps = truth["fps"]
    rows = read_rows(run_dir)
    errors: dict[str, dict[str, list[float]]] = {
        role: {"near": [], "far": []} for role in ("me", "opponent")
    }
    wrong_person, gaps, samples = [], {}, 0
    hits = {"airborne_true": 0, "airborne_hit": 0, "grounded": 0, "false_airborne": 0}
    for row in rows:
        real = truth["frames"][round(row["t"] * fps)]
        role = row["role"]
        if role == "me":
            samples += 1
        if row["x"] is None:
            gaps[row["reason"]] = gaps.get(row["reason"], 0) + 1
            continue
        person = real[role]
        other = real["opponent" if role == "me" else "me"]
        miss = np.hypot(row["x"] - person["x"], row["y"] - person["y"])
        swapped = np.hypot(row["x"] - other["x"], row["y"] - other["y"])
        if miss > 1.0 and swapped < miss:
            if role == "me":
                wrong_person.append(row["t"])
            continue
        if person["airborne"]:
            hits["airborne_true"] += 1
            hits["airborne_hit"] += row["airborne"]
            continue
        hits["grounded"] += 1
        hits["false_airborne"] += row["airborne"]
        errors[role][person["side"]].append(float(miss))

    mine = [r for r in rows if r["role"] == "me"]
    tracked = sum(r["x"] is not None for r in mine)
    correct = tracked - len(wrong_person)
    print(f"samples {samples}")
    print(f"owner reported tracked: {tracked}/{samples} = {100 * tracked / samples:.1f}%")
    print(
        f"owner tracked AND the right person: {correct}/{samples} = {100 * correct / samples:.1f}%"
    )
    if wrong_person:
        print(
            f"  wrong person labelled owner: {len(wrong_person)} samples, "
            f"t={wrong_person[0]:.1f} to {wrong_person[-1]:.1f} s"
        )
    for reason, count in gaps.items():
        print(f"  gap '{reason}': {count} samples")
    for role, sides in errors.items():
        for side, values in sides.items():
            print(f"position error {role:8s} {side:4s}: {_stats(values)}")
    for side in ("near", "far"):
        print(
            f"position error both players {side:4s}: "
            f"{_stats(errors['me'][side] + errors['opponent'][side])}"
        )
    print(
        f"airborne: caught {hits['airborne_hit']}/{hits['airborne_true']} truly airborne; "
        f"false {hits['false_airborne']}/{hits['grounded']} grounded"
    )

    result = load_result(run_dir)
    for start, end in truth["stand_still"]:
        reported = Odometer()
        naive, previous = 0.0, None
        for r in mine:
            if start <= r["t"] < end and r["x"] is not None:
                reported.add(r["t"], None if r["airborne"] else (r["x"], r["y"]))
                if previous:
                    naive += np.hypot(r["x"] - previous[0], r["y"] - previous[1])
                previous = (r["x"], r["y"])
        span = end - start
        print(
            f"standing still {start:.0f}-{end:.0f} s: reported {reported.distance_m:.3f} m "
            f"= {reported.distance_m / span:.4f} m/s (unsmoothed sum {naive / span:.3f} m/s)"
        )
    real_path = 0.0
    previous = None
    for r in mine:
        here = truth["frames"][round(r["t"] * fps)]["me"]
        if previous:
            step = np.hypot(here["x"] - previous["x"], here["y"] - previous["y"])
            real_path += step
        previous = here
    print(f"owner distance: reported {result.distance_m:.1f} m, true path {real_path:.1f} m")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo-dir", type=Path, default=Path("data/demo"))
    parser.add_argument("--model", default="fast", choices=["fast", "balanced"])
    parser.add_argument("--backend", default="auto")
    parser.add_argument("--sample-fps", type=float, default=10.0)
    args = parser.parse_args()
    video = probe(args.demo_dir / "demo.mp4")
    truth, points, clicks = clicks_and_calibration(args.demo_dir)
    calibration = calibrate(points, video.width, video.height)
    out_dir = Path("data/eval") / f"{args.model}-{args.backend}-{args.sample_fps:g}"
    shutil.rmtree(out_dir, ignore_errors=True)
    run = LiveRun(
        "eval",
        video,
        calibration,
        # nobody is here to answer a prompt, so an end change is recorded as a gap
        RunConfig(
            model=args.model,
            backend=args.backend,
            sample_fps=args.sample_fps,
            pause_on_end_change=False,
        ),
        clicks,
        out_dir,
        lambda frame, jpeg: None,
        lambda state: print(f"[{state.status}] {state.message}") if state.message else None,
    )
    started = time.perf_counter()
    run.start()
    run.join()
    state = run.state
    if state.status != "done":
        raise SystemExit(f"run {state.status}: {state.error}")
    print(
        f"backend {state.backend_used}, model {args.model}, "
        f"wall {time.perf_counter() - started:.1f} s "
        f"(including model loading), processing {state.stats.process_fps:.1f} samples/s"
    )
    report(out_dir, truth)


if __name__ == "__main__":
    main()
