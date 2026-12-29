import { useCallback, useState, type KeyboardEvent } from "react";
import { api, messageOf } from "../api";
import { ARROWS, FrameCanvas } from "../components/FrameCanvas";
import { Notice } from "../components/Notice";
import { Scrubber } from "../components/Scrubber";
import { COLOURS, drawCourtLines, tag } from "../lib/draw";
import { toSurface, type Size } from "../lib/geometry";
import { clock } from "../lib/format";
import { useFrame } from "../lib/useFrame";
import { backendName } from "../lib/words";
import type { BackendName, IdentityClick, ModelName, SavedCalibration, VideoInfo } from "../types";

interface Props {
  video: VideoInfo;
  calibration: SavedCalibration;
  onStarted: (runId: string) => void;
}

export function YouScreen({ video, calibration, onStarted }: Props) {
  const [startMin, setStartMin] = useState(0);
  const [startSec, setStartSec] = useState(0);
  const [minutes, setMinutes] = useState(2);
  const [whole, setWhole] = useState(false);
  const [sampleFps, setSampleFps] = useState(10);
  const [model, setModel] = useState<ModelName>("fast");
  const [backend, setBackend] = useState<BackendName>("auto");
  const [pauseOnEndChange, setPauseOnEndChange] = useState(true);
  const [t, setT] = useState(0);
  const [click, setClick] = useState<IdentityClick | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const { still, error: frameError, loading } = useFrame(video.id, t);

  const start = whole ? 0 : startMin * 60 + startSec;
  const end = whole ? null : Math.min(video.duration_s, start + minutes * 60);
  const segmentValid = start < video.duration_s && (end === null || end > start);
  const clickInside = click !== null && click.t >= start - 0.5 && (end === null || click.t < end);

  const jump = (seconds: number) => {
    setT(Math.min(Math.max(0, seconds), Math.max(0, video.duration_s - 0.05)));
    setClick(null);
  };

  const mark = (px: number, py: number) => still && setClick({ t: still.time, px, py });

  const key = (e: KeyboardEvent) => {
    const arrow = ARROWS[e.key];
    if (arrow) {
      e.preventDefault();
      const step = e.shiftKey ? 40 : 8;
      const from = click ?? { px: video.width / 2, py: video.height / 2 };
      const clamp = (v: number, max: number) => Math.min(Math.max(v, 0), max);
      mark(clamp(from.px + arrow[0] * step, video.width), clamp(from.py + arrow[1] * step, video.height));
    } else if (e.key === "Enter" && !click) {
      mark(video.width / 2, video.height / 2);
    }
  };

  const draw = useCallback(
    (ctx: CanvasRenderingContext2D, surface: Size) => {
      drawCourtLines(ctx, calibration.result.lines, video, surface);
      if (!click) return;
      const [x, y] = toSurface([click.px, click.py], video, surface);
      ctx.strokeStyle = COLOURS.you;
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.arc(x, y, 14, 0, Math.PI * 2);
      ctx.stroke();
      tag(ctx, "You", x, y - 16, COLOURS.you);
    },
    [calibration, click, video],
  );

  async function run() {
    if (!click) return;
    setStarting(true);
    setError(null);
    try {
      const state = await api.startRun(
        video.id,
        {
          start_s: start,
          end_s: end,
          sample_fps: sampleFps,
          model,
          backend,
          pause_on_end_change: pauseOnEndChange,
        },
        click,
      );
      onStarted(state.id);
    } catch (e) {
      setError(messageOf(e));
      setStarting(false);
    }
  }

  const whole_number = (value: string) => Math.max(0, Math.floor(Number(value) || 0));

  return (
    <div className="screen">
      <section className="panel media">
        <FrameCanvas
          video={video}
          image={still?.image ?? null}
          label="Video frame. Click yourself. Or use arrow keys to move the marker."
          draw={draw}
          onDown={({ at }) => mark(at[0], at[1])}
          onKey={key}
          overlay={frameError && <Notice tone="error">{frameError}</Notice>}
        />
        <Scrubber
          value={t}
          duration={video.duration_s}
          shownTime={still?.time ?? null}
          loading={loading}
          onChange={jump}
        />
      </section>

      <aside className="panel side">
        <div className="side-body">
        <h2>Click yourself</h2>
        <p>
          Click your body on a frame near the start of the segment. This tells the app which side of the
          net you are on until you say otherwise.
        </p>
        {click ? (
          <p className="num">Marked at {clock(click.t, 1)}.</p>
        ) : (
          <p className="muted">Not marked yet.</p>
        )}

        <h3>What to process</h3>
        <label className="check">
          <input type="checkbox" checked={whole} onChange={(e) => setWhole(e.target.checked)} />
          Whole match ({clock(video.duration_s)})
        </label>
        <p className="muted small">
          Try 2 minutes first to check the tracking. A whole match takes much longer.
        </p>
        {!whole && (
          <div className="row">
            <label>
              <span>Start min</span>
              <input
                type="number"
                min={0}
                value={startMin}
                onChange={(e) => {
                  const m = whole_number(e.target.value);
                  setStartMin(m);
                  jump(m * 60 + startSec);
                }}
              />
            </label>
            <label>
              <span>Start sec</span>
              <input
                type="number"
                min={0}
                max={59}
                value={startSec}
                onChange={(e) => {
                  const s = Math.min(59, whole_number(e.target.value));
                  setStartSec(s);
                  jump(startMin * 60 + s);
                }}
              />
            </label>
            <label>
              <span>Length min</span>
              <input
                type="number"
                min={0.5}
                step={0.5}
                value={minutes}
                onChange={(e) => setMinutes(Number(e.target.value))}
              />
            </label>
          </div>
        )}
        <label className="check">
          <input
            type="checkbox"
            checked={pauseOnEndChange}
            onChange={(e) => setPauseOnEndChange(e.target.checked)}
          />
          Pause if we seem to change ends
        </label>
        <p className="muted small">Keeps your track complete. The run waits until you click yourself.</p>
        <label>
          <span>Samples per second</span>
          <select value={sampleFps} onChange={(e) => setSampleFps(Number(e.target.value))}>
            <option value={5}>5</option>
            <option value={10}>10</option>
            <option value={15}>15</option>
          </select>
        </label>
        <p className="muted small">How often a position is measured. More is smoother and slower.</p>
        <label>
          <span>Model</span>
          <select value={model} onChange={(e) => setModel(e.target.value as ModelName)}>
            <option value="fast">Fast</option>
            <option value="balanced">Balanced</option>
          </select>
        </label>
        <p className="muted small">Balanced uses larger pose models and takes longer.</p>
        <label>
          <span>Backend</span>
          <select value={backend} onChange={(e) => setBackend(e.target.value as BackendName)}>
            <option value="auto">Auto</option>
            <option value="openvino_gpu">{backendName("openvino_gpu")}</option>
            <option value="openvino_cpu">{backendName("openvino_cpu")}</option>
            <option value="onnxruntime">{backendName("onnxruntime")}</option>
          </select>
        </label>
        <p className="muted small">What runs the models. Leave on Auto unless comparing speed.</p>

        </div>
        <div className="side-foot">
        {!segmentValid && <Notice tone="warn">The segment starts after the video ends.</Notice>}
        {click && !clickInside && (
          <Notice tone="warn">Your click is outside the segment. Click again on a frame inside it.</Notice>
        )}
        {click && clickInside && click.t > start + 1 && (
          <Notice tone="warn">
            Tracking of you begins at your click. The {Math.round(click.t - start)} s before it will be a
            gap.
          </Notice>
        )}
        {error && <Notice tone="error">{error}</Notice>}
        <button
          type="button"
          className="primary"
          disabled={!clickInside || !segmentValid || starting}
          onClick={() => void run()}
        >
          {starting ? "Starting..." : "Start"}
        </button>
        </div>
      </aside>
    </div>
  );
}
