"""The gallery of other people's looks, including when it is full."""

import numpy as np
from test_engine import Run
from test_identity import CLICK_A, RED_BLACK, WHITE_BLUE, my_x, scene

from extract.appearance import PART_SIZE
from extract.looks import GALLERY_MAX, Gallery


def look(colour: int) -> dict[str, np.ndarray]:
    histogram = np.zeros(PART_SIZE, np.float32)
    histogram[[colour % 64, 64 + colour % 12]] = 1.0
    return {"torso": histogram, "thigh": histogram.copy()}


def test_a_full_gallery_drops_the_least_seen_entry_wherever_it_is():
    gallery = Gallery()
    for colour in range(GALLERY_MAX):
        for _ in range(1 if colour == 7 else 3):
            gallery.see([look(colour)])
    first = gallery.entries[0]
    gallery.see([look(40)])
    assert len(gallery.entries) == GALLERY_MAX
    assert gallery.entries[0] is first
    assert sorted(e.count for e in gallery.entries) == [1] + [3] * (GALLERY_MAX - 1)
    for colour in range(41, 90):  # far more people than it holds
        gallery.see([look(colour), look(colour + 1)])
    assert len(gallery.entries) == GALLERY_MAX
    again = Gallery()
    again.load(gallery.to_list())
    assert len(again.rivals([])) == len(gallery.rivals([]))


def test_a_run_with_many_different_people_passing_through(tmp_path):
    hues = [
        (int(40 + 50 * (i % 5)), int(30 + 70 * (i // 5 % 4)), int(220 - 40 * (i % 6)))
        for i in range(30)
    ]

    def person(n: int) -> int:
        return min(n // 12, 29)  # someone new every 0.4 s

    def script(n: int):
        # one place per person, off your court side, so each is painted in their own colours
        others = [(8.7, 2.0)] * 30
        others[person(n)] = (5.5, 1.5)
        return [(2.0, 3.0), (4.0, 10.0), *others]

    outfits = (RED_BLACK, WHITE_BLUE, *[(h, h[::-1]) for h in hues])
    video = scene(tmp_path, script, outfits=outfits)
    r = Run(video, tmp_path / "run", script=script, identity=CLICK_A, pause_on_end_change=False)
    state = r.finish()
    assert state.status == "done", state.error
    assert len(r.run._gallery.entries) == GALLERY_MAX
    assert len(my_x(tmp_path / "run")) == 120
