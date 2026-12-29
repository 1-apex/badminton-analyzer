import { useCallback, useEffect, useRef, useState } from "react";
import { api, messageOf } from "../api";
import { FrameCanvas } from "../components/FrameCanvas";
import { CLOTHING_TOO_ALIKE, LIVE_CAVEAT, Notice } from "../components/Notice";
import { drawCourtLines, drawMinimap, drawPeople, fitCanvas, type OverlayToggles } from "../lib/draw";
import { clock, duration } from "../lib/format";
import { COURT_LENGTH, COURT_WIDTH, hitsSomeone, onCourt, type Size } from "../lib/geometry";
import { pushBounded, type TrailPoint } from "../lib/history";
import { followRun, type LivePicture } from "../lib/liveSocket";
import { useFrame } from "../lib/useFrame";
import { backendName, plainMessage } from "../lib/words";
import type { IdentityClick, RunState, SavedCalibration, VideoInfo } from "../types";

interface Props {
  runId: string;
  video: VideoInfo;
  calibration: SavedCalibration | null;
  onState: (state: RunState) => void;
  onResult: () => void;
}

const TRAIL_SECONDS = 8;
const LOG_LIMIT = 100;

interface LogEntry {
  id: number;
  t: number | null;
  text: string;
}

const STATUS_TEXT: Record<RunState["status"], string> = {
  loading_models: "Loading models",
  running: "Running",
  paused: "Paused",
  stopped: "Stopped",
  done: "Finished",
  failed: "Failed",
};

export function LiveScreen({ runId, video, calibration, onState, onResult }: Props) {
  const [state, setState] = useState<RunState | null>(null);
  const [picture, setPicture] = useState<LivePicture | null>(null);
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [picking, setPicking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [log, setLog] = useState<LogEntry[]>([]);
  const [show, setShow] = useState<OverlayToggles>({ skeletons: true, boxes: true, lines: true, feet: true });

  // Frames live in refs; React re-renders the readouts a few times a second, not per frame.
  const latest = useRef<LivePicture | null>(null);
  const handedOver = useRef<LivePicture | null>(null);
  const trail = useRef<TrailPoint[]>([]);
  const heat = useRef<number[][] | null>(null);
  const logId = useRef(0);
  const lastStatus = useRef<string | null>(null);
  const lastGap = useRef<string | null>(null);
  const lastMessage = useRef<string | null>(null);
  const doubted = useRef(false);
  // Changes when the engine withdraws samples, so the heatmap is read again at once.
  const [withdrawals, setWithdrawals] = useState(0);
  // Set from the socket, not from the animation loop, which stops in a background tab.
  const [doubt, setDoubt] = useState(false);
  const [miss, setMiss] = useState<string | null>(null);
  const minimap = useRef<HTMLCanvasElement>(null);
  const minimapDirty = useRef(true);
  const resumeAfterPick = useRef(false);

  const note = useCallback((text: string, t: number | null) => {
    const entry = { id: ++logId.current, t, text };
    setLog((entries) => [entry, ...entries].slice(0, LOG_LIMIT));
  }, []);

  useEffect(() => {
    const close = followRun(runId, {
      onState: (next) => {
        setState(next);
        onState(next);
        // What is saved is final once a run ends; a late withdrawal must not linger here.
        if (next.status === "done" || next.status === "stopped" || next.status === "failed") {
          trail.current.length = 0;
          minimapDirty.current = true;
        }
        if (next.status !== lastStatus.current) {
          lastStatus.current = next.status;
          const early =
            next.status === "done" && next.ended_early_at_s != null
              ? `The video ended early at ${clock(next.ended_early_at_s)}`
              : null;
          note(next.error ?? early ?? STATUS_TEXT[next.status], latest.current?.frame.t ?? null);
        }
        if (next.message !== lastMessage.current) {
          lastMessage.current = next.message;
          if (next.message && next.message !== STATUS_TEXT[next.status]) {
            note(plainMessage(next.message), latest.current?.frame.t ?? null);
          }
        }
      },
      onPicture: (next) => {
        // A picture React never received can be freed now; the shown one is freed on replacement.
        if (latest.current !== handedOver.current) latest.current?.image.close();
        latest.current = next;
        const { frame } = next;
        const me = frame.people.find((p) => p.role === "me");
        const points = trail.current;
        // The engine has just withdrawn recent positions: the trail may show the wrong person.
        if (frame.needs_identity && !doubted.current) {
          points.length = 0;
          setWithdrawals((n) => n + 1);
        }
        doubted.current = frame.needs_identity === true;
        setDoubt(doubted.current);
        if (me?.court_xy && !me.airborne) {
          const last = points[points.length - 1];
          pushBounded(
            points,
            {
              t: frame.t,
              xy: me.court_xy,
              breakBefore: !last || frame.t - last.t > 1 || lastGap.current !== null,
            },
            600,
          );
        }
        while (points[0] && frame.t - points[0].t > TRAIL_SECONDS) points.shift();
        if (frame.gap_reason !== lastGap.current) {
          note(frame.gap_reason ? `Lost you: ${frame.gap_reason}` : "Tracking you again", frame.t);
          lastGap.current = frame.gap_reason;
        }
        minimapDirty.current = true;
      },
      onConnection: setConnected,
      onError: setError,
    });
    return () => {
      close();
      latest.current?.image.close();
      handedOver.current = null;
      latest.current = null;
      trail.current = [];
    };
  }, [runId, note, onState]);

  useEffect(() => {
    let animation = 0;
    let shown: LivePicture | null = null;
    let lastRender = 0;
    const tick = (now: number) => {
      const current = latest.current;
      // Hand the newest picture to React at most about 30 times a second.
      if (current !== shown && now - lastRender > 30) {
        shown = current;
        lastRender = now;
        handedOver.current = current;
        setPicture(current);
      }
      const canvas = minimap.current;
      const ctx = canvas?.getContext("2d");
      if (canvas && ctx) {
        const size = fitCanvas(canvas);
        if (size.resized || minimapDirty.current) {
          minimapDirty.current = false;
          drawMinimap(ctx, size, {
            heat: heat.current,
            trail: trail.current,
            players: (current?.frame.people ?? []).flatMap((p) =>
              p.role !== "other" && p.court_xy ? [{ role: p.role, xy: p.court_xy }] : [],
            ),
          });
        }
      }
      animation = requestAnimationFrame(tick);
    };
    animation = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(animation);
  }, []);

  // Freed only after the next picture has replaced it, never while it can still be drawn.
  useEffect(() => () => picture?.image.close(), [picture]);

  // The server counts every processed frame, so its heatmap is complete even after a reload.
  const status = state?.status;
  useEffect(() => {
    let live = true;
    const load = () =>
      api
        .heatmap(runId)
        .then((rows) => {
          if (!live) return;
          heat.current = rows;
          minimapDirty.current = true;
        })
        .catch((e) => live && setError(messageOf(e)));
    void load();
    const timer = status === "running" ? window.setInterval(() => void load(), 2000) : undefined;
    return () => {
      live = false;
      window.clearInterval(timer);
    };
  }, [runId, status, withdrawals]);

  const act = useCallback(async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
      return true;
    } catch (e) {
      setError(messageOf(e));
      return false;
    } finally {
      setBusy(false);
    }
  }, []);

  async function startPicking() {
    resumeAfterPick.current = status === "running";
    if (status === "running" && !(await act(() => api.control(runId, "pause")))) return;
    setPicking(true);
  }

  // Asked of the server, so that a reload while paused still knows who paused. Unknown (null)
  // until answered.
  const [pausedByUser, setPausedByUser] = useState<boolean | null>(null);
  useEffect(() => {
    if (status !== "paused") return;
    let live = true;
    api
      .pauseOrigin(runId)
      .then((origin) => live && setPausedByUser(origin.by_user))
      .catch((e) => live && setError(messageOf(e)));
    return () => {
      live = false;
      setPausedByUser(null);
    };
  }, [runId, status]);

  // The engine paused itself because it suspects an end change.
  const waitingForYou =
    status === "paused" &&
    doubt &&
    pausedByUser === false &&
    state?.config.pause_on_end_change === true;

  useEffect(() => {
    if (!waitingForYou) return;
    const usual = document.title;
    document.title = "Waiting for you - Movement analyzer";
    return () => {
      document.title = usual;
    };
  }, [waitingForYou]);

  // The owner may not be visible in the frame the run paused on (mid change of ends), so
  // they can look ahead and click a later one. The engine applies the click from there.
  const [ahead, setAhead] = useState(0);
  const aheadT =
    waitingForYou && ahead > 0 && picture ? Math.min(picture.frame.t + ahead, video.duration_s) : null;
  const later = useFrame(video.id, aheadT);
  useEffect(() => {
    if (!waitingForYou) setAhead(0);
  }, [waitingForYou]);

  async function carryOn() {
    setMiss(null);
    await act(() => api.control(runId, "resume"));
  }

  // After a re-pick: was the app already on the wrong person, and since when?
  const [correcting, setCorrecting] = useState<IdentityClick | null>(null);
  const [wrongFrom, setWrongFrom] = useState<number | null>(null);
  const earlier = useFrame(video.id, correcting ? wrongFrom : null);

  async function stopPicking() {
    setCorrecting(null);
    setWrongFrom(null);
    setPicking(false);
    if (resumeAfterPick.current) await act(() => api.control(runId, "resume"));
  }

  async function pick(px: number, py: number) {
    if (aheadT !== null && (later.loading || !later.still)) return;
    const t = aheadT !== null ? later.still?.time : picture?.frame.t;
    if (t === undefined) return;
    if (waitingForYou && aheadT === null && !hitsSomeone([px, py], picture?.frame.people ?? [])) {
      setMiss("That click was not on a player on your court. Click yourself.");
      return;
    }
    if (!waitingForYou) {
      setCorrecting({ t, px, py });
      return;
    }
    if (await act(() => api.identity(runId, { t, px, py }))) {
      note("You clicked yourself again", t);
      setPicking(false);
      await carryOn();
    }
  }

  async function sendCorrection(from: number | null) {
    if (!correcting) return;
    const click = from === null ? correcting : { ...correcting, wrong_from: from };
    if (!(await act(() => api.identity(runId, click)))) return;
    note("You clicked yourself again", click.t);
    if (from !== null) {
      // The engine turns these into a gap; the map should not keep showing them.
      trail.current = trail.current.filter((p) => p.t < from);
      minimapDirty.current = true;
      setWithdrawals((n) => n + 1);
      note("Marked as the wrong person from here", from);
    }
    await stopPicking();
  }

  // Until tracking has something to show, the segment's first frame stands in, dimmed.
  const waiting = !picture || status === "loading_models";
  const { still } = useFrame(video.id, waiting && state ? state.config.start_s : null);

  const choosing = picking || waitingForYou;

  const draw = useCallback(
    (ctx: CanvasRenderingContext2D, surface: Size) => {
      if (waiting) {
        ctx.fillStyle = "rgba(10, 12, 14, 0.72)";
        ctx.fillRect(0, 0, surface.width, surface.height);
        return;
      }
      if (show.lines && calibration) drawCourtLines(ctx, calibration.result.lines, video, surface);
      // A later still has no detections yet, so nothing from the paused frame is drawn on it.
      if (picture && aheadT === null && wrongFrom === null) {
        drawPeople(ctx, picture.frame.people, video, surface, show, choosing);
      }
    },
    [picture, show, calibration, video, choosing, waiting, aheadT, wrongFrom],
  );

  const frame = picture?.frame;
  // The engine says why it wants a click; it is not always a change of ends.
  const reason = plainMessage(frame?.gap_reason ?? "Click yourself to continue");
  const startS = state?.config.start_s ?? 0;
  const endedEarly = state?.ended_early_at_s ?? null;
  const stats = frame && status === "running" ? frame.stats : state?.stats;
  const speed = state && stats ? stats.process_fps / state.config.sample_fps : 0;
  const total = stats ? stats.decode_ms + stats.detect_ms + stats.pose_ms : 0;
  const progress = stats && stats.total_frames ? stats.processed_frames / stats.total_frames : 0;
  const resumable = status === "stopped" || status === "failed";

  const needsYou =
    !choosing && !waiting && frame?.needs_identity === true && (status === "running" || status === "paused");
  const overlay = (
    <>
      {!connected && <Notice tone="warn">Not connected to the server. Retrying.</Notice>}
      {error && <Notice tone="error">{error}</Notice>}
      {state?.error && <Notice tone="error">{state.error}</Notice>}
      {needsYou && (
        <button type="button" className="banner ask" disabled={busy} onClick={() => void startPicking()}>
          <strong>{reason}</strong>
        </button>
      )}
      {!choosing && !needsYou && !waiting && frame?.gap_reason && status !== "done" && (
        <div className="banner lost" role="status">
          <strong>Not tracking you:</strong> {frame.gap_reason}
        </div>
      )}
    </>
  );

  return (
    <div className="screen live">
      <section className="panel media">
        <div className="toolbar">
          <span className={`status status-${waitingForYou ? "waiting" : (status ?? "none")}`}>
            {waitingForYou
              ? "Waiting for you"
              : status === "done" && endedEarly !== null
                ? "Ended early"
                : state
                  ? STATUS_TEXT[state.status]
                  : "Connecting"}
          </span>
          {status === "running" && (
            <button type="button" disabled={busy} onClick={() => void act(() => api.control(runId, "pause"))}>
              Pause
            </button>
          )}
          {status === "paused" && !choosing && (
            <button type="button" disabled={busy} onClick={() => void act(() => api.control(runId, "resume"))}>
              Resume
            </button>
          )}
          {(status === "running" || status === "paused" || status === "loading_models") && (
            <button type="button" disabled={busy} onClick={() => void act(() => api.control(runId, "stop"))}>
              Stop
            </button>
          )}
          {resumable && (
            <button
              type="button"
              className="primary"
              disabled={busy}
              onClick={() => void act(() => api.control(runId, "resume"))}
            >
              Continue processing
            </button>
          )}
          {(status === "running" || status === "paused") && !choosing && (
            <button type="button" disabled={busy || !picture} onClick={() => void startPicking()}>
              I changed ends / wrong person
            </button>
          )}
          {(status === "done" || status === "stopped") && (
            <button type="button" onClick={onResult}>
              See result
            </button>
          )}
          <span className="spacer" />
          <fieldset className="toggles">
            <legend className="sr-only">Overlays</legend>
            {(
              [
                ["skeletons", "Skeletons"],
                ["boxes", "Boxes"],
                ["lines", "Court lines"],
                ["feet", "Foot points"],
              ] as const
            ).map(([key, label]) => (
              <label key={key}>
                <input
                  type="checkbox"
                  checked={show[key]}
                  onChange={(e) => setShow({ ...show, [key]: e.target.checked })}
                />
                {label}
              </label>
            ))}
          </fieldset>
        </div>

        <div className={choosing ? "stage-slot picking" : "stage-slot"}>
          <FrameCanvas
            video={video}
            image={
              (waiting
                ? still?.image
                : aheadT !== null
                  ? later.still?.image
                  : wrongFrom !== null
                    ? earlier.still?.image
                    : picture?.image) ?? null
            }
            label="Live video with tracking overlays"
            draw={draw}
            onDown={({ at }) => choosing && !correcting && void pick(at[0], at[1])}
            overlay={overlay}
          >
            {() =>
              waiting ? (
                <div className="stage-message">
                  <div>
                    <strong>{state ? STATUS_TEXT[state.status] : "Connecting"}</strong>
                    <span>{state?.message ? plainMessage(state.message) : "Waiting for the first frame."}</span>
                  </div>
                </div>
              ) : null
            }
          </FrameCanvas>
        </div>

        <div className="progress-row">
          <progress value={progress} max={1} aria-label="Processing progress" />
          <span className="num">
            {stats?.processed_frames ?? 0} / {stats?.total_frames ?? 0} frames
            {frame && `, video time ${clock(frame.t, 1)}`}
          </span>
        </div>

        <div className="below">
          {correcting ? (
            <div className="prompt" role="alert">
              <strong>Was the app following the wrong person before this?</strong>
              {wrongFrom === null ? (
                <div className="row tight">
                  <button type="button" disabled={busy} onClick={() => void sendCorrection(null)}>
                    No
                  </button>
                  <button type="button" onClick={() => setWrongFrom(correcting.t)}>
                    Yes, from...
                  </button>
                  <button type="button" onClick={() => void stopPicking()}>
                    Cancel
                  </button>
                </div>
              ) : (
                <>
                  <div className="row tight">
                    <button type="button" onClick={() => setWrongFrom(Math.max(startS, wrongFrom - 1))}>
                      -1 s
                    </button>
                    <input
                      type="range"
                      className="grow"
                      min={startS}
                      max={correcting.t}
                      step={0.1}
                      value={wrongFrom}
                      aria-label="Wrong person from"
                      aria-valuetext={clock(wrongFrom, 1)}
                      onChange={(e) => setWrongFrom(Number(e.target.value))}
                    />
                    <button type="button" onClick={() => setWrongFrom(Math.min(correcting.t, wrongFrom + 1))}>
                      +1 s
                    </button>
                  </div>
                  <div className="row tight">
                    <span className="num">
                      Wrong from {clock(wrongFrom, 1)} to {clock(correcting.t, 1)}: this becomes a gap.
                    </span>
                    <button type="button" className="primary" disabled={busy} onClick={() => void sendCorrection(wrongFrom)}>
                      Confirm
                    </button>
                    <button type="button" onClick={() => setWrongFrom(null)}>
                      Back
                    </button>
                  </div>
                </>
              )}
            </div>
          ) : choosing ? (
            <div className={waitingForYou ? "prompt waiting" : "prompt"} role="alert">
              <strong>{waitingForYou ? reason : "Click yourself in the picture."}</strong>
              <div className="row tight">
                {aheadT === null && (
                  <>
                    <span role="status">{(waitingForYou && miss) || "Click in the picture, or choose a number:"}</span>
                    {frame?.people
                      .filter((p) => onCourt(p.court_xy))
                      .map((person, i) => (
                        <button
                          key={i}
                          type="button"
                          disabled={busy}
                          onClick={() => {
                            const [x1, y1, x2, y2] = person.box;
                            void pick((x1 + x2) / 2, (y1 + y2) / 2);
                          }}
                        >
                          {i + 1}
                        </button>
                      ))}
                  </>
                )}
                {waitingForYou ? (
                  <button type="button" disabled={busy} onClick={() => void carryOn()}>
                    Continue without me marked
                  </button>
                ) : (
                  <button type="button" onClick={() => void stopPicking()}>
                    Cancel
                  </button>
                )}
              </div>
              {waitingForYou && (
                <div className="row tight">
                  <span>Not in this picture? Look later:</span>
                  <button type="button" disabled={ahead === 0} onClick={() => setAhead(ahead - 1)}>
                    -1 s
                  </button>
                  <button type="button" onClick={() => setAhead(ahead + 1)}>
                    +1 s
                  </button>
                  <button type="button" onClick={() => setAhead(ahead + 5)}>
                    +5 s
                  </button>
                  {aheadT !== null && (
                    <span className="num">
                      {later.loading ? "Loading" : `Showing ${clock(later.still?.time ?? aheadT, 1)}, gap until then`}
                    </span>
                  )}
                </div>
              )}
            </div>
          ) : (
            <>
              <h3>Event log</h3>
              <ul className="log num" aria-live="polite">
                {log.map((entry) => (
                  <li key={entry.id}>
                    <span className="muted">{entry.t === null ? "" : clock(entry.t, 1)}</span>
                    {entry.text}
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      </section>

      <aside className="panel side">
        <div className="side-body">
        <div className="legend">
          <span className="key you">You (circle)</span>
          <span className="key opponent">Opponent (square)</span>
          <span className="key heat">Where you have been</span>
        </div>
        <canvas
          ref={minimap}
          className="minimap"
          style={{ aspectRatio: `${COURT_WIDTH} / ${COURT_LENGTH}` }}
          aria-label="Top-down court with player positions, your recent trail and a heatmap"
        />
        <dl className="readouts num">
          <div>
            <dt>Distance (low)</dt>
            <dd>{stats ? `${stats.me_distance_m.toFixed(1)} m` : "-"}</dd>
          </div>
          <div>
            <dt>Speed</dt>
            <dd>
              {status === "running" && stats?.me_speed_mps != null
                ? `${stats.me_speed_mps.toFixed(1)} m/s`
                : "-"}
            </dd>
          </div>
          <div>
            <dt>You were tracked</dt>
            <dd>{stats ? `${stats.me_tracked_pct.toFixed(0)}%` : "-"}</dd>
          </div>
          <div>
            <dt>Processing speed</dt>
            <dd>{status === "running" && speed > 0 ? `${speed.toFixed(2)}x real time` : "-"}</dd>
          </div>
          <div>
            <dt>Time remaining</dt>
            <dd>{status === "running" ? duration(stats?.eta_s ?? null) : "-"}</dd>
          </div>
          <div>
            <dt>Running on</dt>
            <dd className="words">{state?.backend_used ? backendName(state.backend_used) : "-"}</dd>
          </div>
        </dl>

        <h3>Where the time goes, per frame</h3>
        {stats && total > 0 ? (
          <>
            <div className="timebar" aria-hidden>
              <span className="decode" style={{ flexGrow: stats.decode_ms }} />
              <span className="detect" style={{ flexGrow: stats.detect_ms }} />
              <span className="pose" style={{ flexGrow: stats.pose_ms }} />
            </div>
            <p className="timekey num">
              <span className="decode">Decode {stats.decode_ms.toFixed(0)} ms</span>
              <span className="detect">Detect {stats.detect_ms.toFixed(0)} ms</span>
              <span className="pose">Pose {stats.pose_ms.toFixed(0)} ms</span>
            </p>
          </>
        ) : (
          <p className="muted small">No timings yet.</p>
        )}
        </div>
        <div className="side-foot">
          {endedEarly !== null && <Notice tone="error">The video ended early at {clock(endedEarly)}.</Notice>}
          {state?.clothing_too_alike && <Notice tone="warn">{CLOTHING_TOO_ALIKE}</Notice>}
          <p className="muted small">{LIVE_CAVEAT}</p>
        </div>
      </aside>
    </div>
  );
}
