import { useEffect, useRef, useState } from "react";
import { api, messageOf } from "../api";
import { Correction } from "../components/Correction";
import { CLOTHING_TOO_ALIKE, DISTANCE_LOW, Notice, PROVISIONAL } from "../components/Notice";
import { drawMinimap, fitCanvas } from "../lib/draw";
import { clock, duration } from "../lib/format";
import { COURT_LENGTH, COURT_WIDTH } from "../lib/geometry";
import { pathPieces } from "../lib/history";
import { gapLabels, span, trackedStretch } from "../lib/timeline";
import type { RunResult, RunState, VideoInfo } from "../types";

interface Props {
  runId: string;
  video: VideoInfo;
  onBack: () => void;
}

export function ResultScreen({ runId, video, onBack }: Props) {
  const [result, setResult] = useState<RunResult | null>(null);
  const [run, setRun] = useState<RunState | null>(null);
  const [homography, setHomography] = useState<number[][] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showPath, setShowPath] = useState(true);
  const [showHeat, setShowHeat] = useState(true);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [correcting, setCorrecting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [applied, setApplied] = useState<string | null>(null);
  const [failed, setFailed] = useState<string | null>(null);

  // The stretch picked on the timeline; a new pick restarts the control with it.
  const [picked, setPicked] = useState<[number, number] | null>(null);

  async function apply(from: number, to: number | null) {
    setBusy(true);
    setFailed(null);
    try {
      setResult(await api.correct(runId, from, to));
      setApplied(`Removed: ${clock(from, 1)} to ${to === null ? "the end" : clock(to, 1)} is now a gap.`);
      setCorrecting(false);
    } catch (e) {
      setFailed(messageOf(e));
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    let live = true;
    Promise.all([api.result(runId), api.run(runId), api.runCalibration(runId)])
      .then(([r, s, c]) => {
        if (!live) return;
        setHomography(c.homography);
        setResult(r);
        setRun(s);
      })
      .catch((e) => live && setError(messageOf(e)));
    return () => {
      live = false;
    };
  }, [runId]);

  useEffect(() => {
    const element = canvas.current;
    if (!element || !result || !run) return;
    const paint = () => {
      const ctx = element.getContext("2d");
      if (!ctx) return;
      const size = fitCanvas(element);
      const pieces = showPath ? pathPieces(result.points, 1.5 / run.config.sample_fps) : [];
      drawMinimap(ctx, size, {
        heat: showHeat ? result.heatmap : null,
        paths: pieces.map((piece) => piece.map((p) => [p.x, p.y])),
      });
    };
    const observer = new ResizeObserver(paint);
    observer.observe(element);
    paint();
    return () => observer.disconnect();
  }, [result, run, showPath, showHeat]);

  if (error) {
    return (
      <section className="panel">
        <Notice tone="error">{error}</Notice>
        <button type="button" onClick={onBack}>
          Back to the live view
        </button>
      </section>
    );
  }
  if (!result || !run) return <p className="muted">Loading the result...</p>;

  const gapSeconds = result.gaps.reduce((sum, g) => sum + (g.end_s - g.start_s), 0);
  const from = run.config.start_s;
  const to = run.config.end_s ?? video.duration_s;
  // A run stopped early has only been processed up to here.
  const endedAt = result.ended_early_at_s ?? run.ended_early_at_s ?? null;
  const reached =
    endedAt ??
    (run.status === "done" ? to : Math.min(to, from + run.stats.processed_frames / run.config.sample_fps));

  // A run still in progress is corrected on the Live screen, by clicking yourself.
  const finished = run.status !== "running" && run.status !== "paused" && run.status !== "loading_models";

  return (
    <div className="screen result">
      <section className="panel map-panel">
        <div className="toolbar">
          <h2>Movement map</h2>
          <span className="spacer" />
          <label className="check">
            <input type="checkbox" checked={showPath} onChange={(e) => setShowPath(e.target.checked)} />
            Path
          </label>
          <label className="check">
            <input type="checkbox" checked={showHeat} onChange={(e) => setShowHeat(e.target.checked)} />
            Heatmap
          </label>
        </div>
        <canvas
          ref={canvas}
          className="minimap large"
          style={{ aspectRatio: `${COURT_WIDTH} / ${COURT_LENGTH}` }}
          aria-label="Your path and heatmap on a top-down court, camera end at the bottom"
        />
        {result.points.length === 0 && (
          <p className="muted">You were not tracked in any frame, so there is no path to show.</p>
        )}
      </section>

      <section className="panel details">
        {correcting && (
          <>
            {failed && <Notice tone="error">{failed}</Notice>}
            <Correction
              key={picked?.join("-") ?? "all"}
              initial={picked}
              points={result.points}
              homography={homography}
              interval={1 / run.config.sample_fps}
              video={video}
              start={from}
              end={reached}
              busy={busy}
              onApply={(a, b) => void apply(a, b)}
              onCancel={() => setCorrecting(false)}
            />
          </>
        )}
        <div className="row tight">
          <h2>Your movement</h2>
          <span className="spacer" />
          {finished && !correcting && (
            <button
              type="button"
              onClick={() => {
                setPicked(null);
                setCorrecting(true);
              }}
            >
              This was not me
            </button>
          )}
        </div>
        {applied && <p role="status">{applied}</p>}
        <Notice tone="warn">{PROVISIONAL}</Notice>
        {endedAt !== null && <Notice tone="error">The video ended early at {clock(endedAt)}.</Notice>}
        {run.clothing_too_alike && <Notice tone="warn">{CLOTHING_TOO_ALIKE}</Notice>}
        {run.status !== "done" && (
          <p>
            This run is not finished, so these cover only the part processed so far.{" "}
            <button type="button" onClick={onBack}>
              Go to the run to continue it
            </button>
          </p>
        )}
        <dl className="readouts big num">
          <div>
            <dt>Distance moved, probably low</dt>
            <dd>{result.distance_m.toFixed(1)} m</dd>
          </div>
          <div>
            <dt>Frames you were tracked</dt>
            <dd>{result.tracked_pct.toFixed(0)}%</dd>
          </div>
          <div>
            <dt>Time without tracking</dt>
            <dd>{duration(gapSeconds)}</dd>
          </div>
        </dl>
        <p className="muted small">{DISTANCE_LOW}</p>
        <h3>Where tracking was lost ({result.gaps.length})</h3>
        <div className="timeline num" role="img" aria-label={`${result.gaps.length} gaps between ${clock(from)} and ${clock(to)}, listed below`}>
          <div className="timeline-labels">
            {gapLabels(result.gaps, from, to).map((label) => (
              <span key={label.text} style={{ left: `${label.left * 100}%` }}>
                {label.text}
              </span>
            ))}
          </div>
          <div
            className={finished ? "timeline-bar pickable" : "timeline-bar"}
            onClick={(e) => {
              if (!finished) return;
              const box = e.currentTarget.getBoundingClientRect();
              const t = from + ((e.clientX - box.left) / box.width) * (to - from);
              const stretch = trackedStretch(result.gaps, from, reached, t);
              if (!stretch) return;
              setPicked(stretch);
              setCorrecting(true);
              e.currentTarget.closest(".details")?.scrollTo({ top: 0 });
            }}
          >
            {reached < to && (
              <span
                className="unprocessed"
                title="Not processed yet"
                style={{ left: `${span(reached, to, from, to).left * 100}%`, right: 0 }}
              />
            )}
            {result.gaps.map((gap, i) => {
              const s = span(gap.start_s, gap.end_s, from, to);
              return (
                <span
                  key={i}
                  className="gap"
                  title={`${i + 1}. ${clock(gap.start_s, 1)} to ${clock(gap.end_s, 1)}: ${gap.reason}`}
                  style={{ left: `${s.left * 100}%`, width: `${s.width * 100}%` }}
                />
              );
            })}
          </div>
          <div className="timeline-ends">
            <span>{clock(from)}</span>
            <span className="timeline-key">
              <i className="tracked" /> tracked <i className="gap" /> lost
              {reached < to && (
                <>
                  {" "}
                  <i className="unprocessed" /> not processed
                </>
              )}
            </span>
            <span>{clock(to)}</span>
          </div>
        </div>
        {finished && (
          <p className="muted small">Click a tracked stretch above to correct it.</p>
        )}
        {result.gaps.length === 0 ? (
          <p className="muted">None recorded.</p>
        ) : (
          <div className="table-scroll">
            <table className="num">
              <thead>
                <tr>
                  <th>No.</th>
                  <th>From</th>
                  <th>To</th>
                  <th>Length</th>
                  <th>Reason</th>
                </tr>
              </thead>
              <tbody>
                {result.gaps.map((gap, i) => (
                  <tr key={i}>
                    <td>{i + 1}</td>
                    <td>{clock(gap.start_s, 1)}</td>
                    <td>{clock(gap.end_s, 1)}</td>
                    <td>{(gap.end_s - gap.start_s).toFixed(1)} s</td>
                    <td>{gap.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
