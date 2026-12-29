"""A file that runs out of picture before the length it promises."""

from pathlib import Path

import av
from fakes import write_video
from test_engine import NEAR_CLICK, Run

from extract.engine import load_result, probe


def cut_video(folder: Path) -> Path:
    """12 s of video with the index at the front, cut to three quarters of its bytes."""
    whole = write_video(folder / "w.mp4", [i / 30 for i in range(360)], codec="libx264")
    cut = folder / "cut.mp4"
    with (
        av.open(str(whole)) as source,
        av.open(str(cut), "w", options={"movflags": "faststart"}) as out,
    ):
        stream = out.add_stream_from_template(source.streams.video[0])
        for packet in source.demux(video=0):
            if packet.dts is not None:
                packet.stream = stream
                out.mux(packet)
    data = cut.read_bytes()
    cut.write_bytes(data[: len(data) * 3 // 4])
    return cut


def test_a_video_that_ends_early_says_so_and_keeps_the_promised_length(tmp_path):
    video = probe(cut_video(tmp_path))
    r = Run(video, tmp_path / "run", identity=NEAR_CLICK, pause_on_end_change=False)
    state = r.finish()
    assert state.status == "done", state.error
    assert state.ended_early_at_s is not None and state.ended_early_at_s < 11
    assert "ended early" in state.message
    assert state.stats.total_frames in (120, 121) and state.stats.processed_frames < 110
    assert load_result(tmp_path / "run").ended_early_at_s == state.ended_early_at_s
    again = Run(video, tmp_path / "run", identity=None, pause_on_end_change=False).finish()
    assert again.ended_early_at_s == state.ended_early_at_s


def test_a_whole_video_is_not_called_early(tmp_path):
    video = probe(write_video(tmp_path / "v.mkv", [i / 30 for i in range(90)]))
    state = Run(video, tmp_path / "run").finish()
    assert state.ended_early_at_s is None and state.message == "Finished"
    assert load_result(tmp_path / "run").ended_early_at_s is None
