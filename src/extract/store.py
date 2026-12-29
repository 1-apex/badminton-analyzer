"""Track rows on disk: atomic Parquet parts plus a JSON state file.

One row per processed sample for the owner (``role="me"``, with a gap ``reason`` when not
tracked) and one for the opponent when tracked. ``k`` is the index on the sampling grid,
``t = start_s + k / sample_fps`` rounded up to the next real frame.
"""

import json
import os
import time
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from extract.geometry import COURT_LENGTH, COURT_WIDTH
from extract.motion import Odometer
from schemas.live import Gap, RunResult, TrackPoint

STATE_FILE = "state.json"
CELL_M = 0.5
SCHEMA = pa.schema(
    [
        ("k", pa.int64()),
        ("t", pa.float64()),
        ("role", pa.string()),
        ("x", pa.float64()),
        ("y", pa.float64()),
        ("airborne", pa.bool_()),
        ("reason", pa.string()),
    ]
)


def _replace(temp: Path, final: Path) -> None:
    """Atomic rename. Windows refuses it while someone is reading the target, so retry."""
    for _ in range(100):
        try:
            os.replace(temp, final)
            return
        except PermissionError:
            time.sleep(0.01)
    os.replace(temp, final)


def _read_table(part: Path) -> pa.Table:
    """The open part is rewritten while a run goes on; Windows may refuse a read meanwhile."""
    for _ in range(100):
        try:
            data = part.read_bytes()  # one snapshot: never footer and pages of two versions
            break
        except PermissionError:
            time.sleep(0.01)
    else:
        data = part.read_bytes()
    return pq.read_table(pa.BufferReader(data))


def write_part(out_dir: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    final = out_dir / f"part-{rows[0]['k']:08d}.parquet"
    temp = final.with_suffix(".parquet.tmp")
    pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), temp)
    _replace(temp, final)


def void_rows(
    out_dir: Path,
    from_k: int,
    reason: str,
    roles: tuple[str, ...] = ("me", "opponent"),
    to_k: float = float("inf"),
) -> None:
    """Withdraw the labels of ``roles`` from sample ``from_k`` to ``to_k`` (both included),
    in parts already written.

    The owner's row stays as a gap with ``reason``; an opponent row is removed.
    """
    for part in sorted(out_dir.glob("part-*.parquet")):
        rows = _read_table(part).to_pylist()
        if not any(from_k <= r["k"] <= to_k and r["role"] in roles for r in rows):
            continue
        kept = []
        for row in rows:
            if from_k <= row["k"] <= to_k and row["role"] in roles:
                if row["role"] != "me":
                    continue
                row |= {"x": None, "y": None, "airborne": False, "reason": reason}
            kept.append(row)
        temp = part.with_suffix(".parquet.tmp")
        pq.write_table(pa.Table.from_pylist(kept, schema=SCHEMA), temp)
        _replace(temp, part)


def read_rows(out_dir: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for part in sorted(out_dir.glob("part-*.parquet")):
        rows.extend(_read_table(part).to_pylist())
    return rows


def write_state(out_dir: Path, state: dict[str, Any]) -> None:
    temp = out_dir / (STATE_FILE + ".tmp")
    temp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    _replace(temp, out_dir / STATE_FILE)


def read_state(out_dir: Path) -> dict[str, Any] | None:
    path = out_dir / STATE_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _heatmap(points: list[TrackPoint]) -> list[list[int]]:
    cols = int(np.ceil(COURT_WIDTH / CELL_M))
    rows = int(np.ceil(COURT_LENGTH / CELL_M))
    grid = np.zeros((rows, cols), dtype=int)
    for p in points:
        if p.airborne:
            continue
        # positions in the margin outside the lines count in the nearest edge cell
        row = min(max(int(p.y // CELL_M), 0), rows - 1)
        col = min(max(int(p.x // CELL_M), 0), cols - 1)
        grid[row, col] += 1
    return grid.tolist()


def load_result(out_dir: str | Path) -> RunResult:
    out_dir = Path(out_dir)
    state = read_state(out_dir)
    if state is None:
        raise FileNotFoundError(f"No run saved in {out_dir}")
    step = 1.0 / state["config"]["sample_fps"]
    mine = [r for r in read_rows(out_dir) if r["role"] == "me"]
    odometer = Odometer()
    points: list[TrackPoint] = []
    gaps: list[Gap] = []
    open_gap: tuple[float, str] | None = None
    for row in mine:
        tracked = row["x"] is not None
        xy = (row["x"], row["y"]) if tracked and not row["airborne"] else None
        odometer.add(row["t"], xy)
        if open_gap and (tracked or row["reason"] != open_gap[1]):
            gaps.append(Gap(start_s=open_gap[0], end_s=row["t"], reason=open_gap[1]))
            open_gap = None
        if tracked:
            points.append(TrackPoint(t=row["t"], x=row["x"], y=row["y"], airborne=row["airborne"]))
        elif open_gap is None:
            open_gap = (row["t"], row["reason"])
    if open_gap:
        gaps.append(Gap(start_s=open_gap[0], end_s=mine[-1]["t"] + step, reason=open_gap[1]))
    return RunResult(
        run_id=state["run_id"],
        points=points,
        gaps=gaps,
        distance_m=odometer.distance_m,
        tracked_pct=100.0 * len(points) / len(mine) if mine else 0.0,
        heatmap=_heatmap(points),
        ended_early_at_s=state.get("ended_early_at_s"),
    )
