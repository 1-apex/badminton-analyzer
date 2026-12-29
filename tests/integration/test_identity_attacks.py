"""QA: ways the wrong person could be saved as the owner without the app noticing.

Real engine, scripted pose backend and painted outfits from the extraction test helpers.
``xfail(strict=True)`` marks an open defect from docs/reviews/phase-0a.md: remove the marker
when it is fixed.
"""

import numpy as np
from fakes import painter, write_video
from test_engine import FRAMES, Run, click

from extract.engine import probe
from extract.store import read_rows

RED = ((40, 40, 210), (25, 25, 25))
WHITE = ((225, 225, 225), (170, 80, 20))
GREEN = ((60, 200, 60), (200, 200, 200))
NAVY = ((90, 40, 30), (25, 25, 25))
ME, OPPONENT, BESIDE_ME = (2.0, 3.0), (4.0, 10.0), (4.0, 3.0)
OFF_COURT = (8.7, 3.0)


def rows_at(tmp_path, place, outfits, painted, detected=None, after_s=0.0):
    """Run the engine; return (owner rows at ``place`` from ``after_s``, run)."""
    paint = painter(painted, list(outfits))
    path = write_video(
        tmp_path / "v.mkv", [n / 30 for n in range(0, FRAMES, 3)], paint=lambda i: paint(3 * i)
    )
    run = Run(
        probe(path),
        tmp_path / "run",
        script=detected or painted,
        identity=click(0, *ME),
        pause_on_end_change=False,
    )
    state = run.finish()
    assert state.status == "done", state.error
    hits = [
        r
        for r in read_rows(tmp_path / "run")
        if r["role"] == "me"
        and r["x"] is not None
        and r["t"] >= after_s
        and np.hypot(r["x"] - place[0], r["y"] - place[1]) < 0.3
    ]
    return hits, run


def test_missed_detection_does_not_hand_the_track_to_a_bystander(tmp_path):
    def everyone(n):
        return [ME, OPPONENT, BESIDE_ME]

    def owner_missed_for_04_s(n):
        return [(8.7, 2.0) if 150 <= n < 162 else ME, OPPONENT, BESIDE_ME]

    wrong, _ = rows_at(
        tmp_path,
        BESIDE_ME,
        (RED, WHITE, GREEN),
        everyone,
        owner_missed_for_04_s,
        after_s=5.5,  # the owner is detected again from 5.4 s
    )
    assert wrong == []


def test_third_person_on_your_half_after_you_left_is_not_labelled_you(tmp_path):
    intruder = (4.5, 2.5)

    def script(n):
        if n < 150:
            return [ME, OPPONENT, OFF_COURT]
        third = OFF_COURT if n < 240 else intruder
        return [(8.7, 2.0), OPPONENT, third]

    wrong, _ = rows_at(tmp_path, intruder, (RED, WHITE, GREEN), script)
    assert wrong == []


def test_identical_kit_is_at_least_announced(tmp_path):
    """A swap cannot be seen here (documented limit); the warning must be on the state."""

    def swap(n):
        return [ME, OPPONENT] if n < 180 else [OPPONENT, ME]

    _, run = rows_at(tmp_path, ME, (NAVY, NAVY), swap)
    assert run.run.state.clothing_too_alike


# same top as the owner, different legs: what the real-model reproduction of F1 used
WHITE_TAN = ((235, 236, 237), (133, 156, 205))
WHITE_OTHER_LEGS = ((235, 236, 237), (205, 133, 156))


def test_same_shirt_bystander_does_not_take_over_after_you_leave(tmp_path):
    stays = (3.8, 2.8)

    def script(n):
        if n < 150:
            return [ME, OPPONENT, OFF_COURT]
        third = OFF_COURT if n < 240 else stays
        return [(8.7, 2.0), OPPONENT, third]

    wrong, _ = rows_at(tmp_path, stays, (WHITE_TAN, RED, WHITE_OTHER_LEGS), script)
    assert wrong == []
