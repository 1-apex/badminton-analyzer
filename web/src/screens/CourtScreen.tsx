import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import { api, messageOf } from "../api";
import { CourtDiagram } from "../components/CourtDiagram";
import { ARROWS, FrameCanvas, type FramePointer } from "../components/FrameCanvas";
import { Loupe } from "../components/Loupe";
import { Notice } from "../components/Notice";
import { Scrubber } from "../components/Scrubber";
import { suggestPoint } from "../lib/courtOrder";
import { COLOURS, drawCourtLines } from "../lib/draw";
import { toSurface, type Size } from "../lib/geometry";
import { pushBounded } from "../lib/history";
import { useFrame } from "../lib/useFrame";
import type { CalibrationPoint, CourtPointDef, SavedCalibration, VideoInfo } from "../types";

interface Props {
  video: VideoInfo;
  calibration: SavedCalibration | null;
  onCalibration: (value: SavedCalibration | null) => void;
  onContinue: () => void;
}

const GRAB_PX = 12;

function reading(result: SavedCalibration["result"]): string {
  const error = result.held_out_error_m ?? result.rms_error_m;
  if (result.held_out_error_m === null) {
    return "Four points always fit exactly, so the number cannot reveal a mistake yet. Add 2 or more.";
  }
  if (error === null) return "No fit error available.";
  const size = error <= 0.05 ? "Very close" : error <= 0.12 ? "Good" : error <= 0.25 ? "Rough" : "Poor";
  const advice = error > 0.12 ? " Zoom in with the loupe and adjust the points." : "";
  return `${size}: a point left out of the fit lands about ${Math.round(error * 100)} cm from where it should.${advice}`;
}

export function CourtScreen({ video, calibration, onCalibration, onContinue }: Props) {
  const [defs, setDefs] = useState<CourtPointDef[]>([]);
  const [points, setPoints] = useState<CalibrationPoint[] | null>(null);
  const [chosen, setChosen] = useState<string | null>(null);
  const [skipped, setSkipped] = useState<Set<string>>(() => new Set());
  const [selected, setSelected] = useState<string | null>(null);
  const [hover, setHover] = useState<FramePointer | null>(null);
  const [t, setT] = useState(() => Math.min(5, video.duration_s / 2));
  const [error, setError] = useState<string | null>(null);
  const [fitting, setFitting] = useState(false);
  const { still, error: frameError, loading } = useFrame(video.id, t);

  const history = useRef<CalibrationPoint[][]>([]);
  const dragging = useRef<string | null>(null);
  const version = useRef(0);
  const saving = useRef<Promise<unknown>>(Promise.resolve());

  useEffect(() => {
    let live = true;
    Promise.all([api.courtPoints(), api.calibration(video.id)])
      .then(([list, saved]) => {
        if (!live) return;
        setDefs(list);
        setPoints(saved?.points ?? []);
        onCalibration(saved);
      })
      .catch((e) => live && setError(messageOf(e)));
    return () => {
      live = false;
    };
  }, [video.id, onCalibration]);

  // Saves run one after another so an older fit can never overwrite a newer one.
  const save = useCallback(
    (next: CalibrationPoint[], confirmed: boolean) => {
      const mine = ++version.current;
      setFitting(true);
      saving.current = saving.current.then(async () => {
        if (mine !== version.current) return;
        try {
          const saved = await api.calibrate(video.id, next, confirmed);
          if (mine !== version.current) return;
          onCalibration(saved);
          setError(null);
        } catch (e) {
          if (mine === version.current) {
            onCalibration(null);
            setError(messageOf(e));
          }
        }
        setFitting(false);
      });
    },
    [video.id, onCalibration],
  );

  /** Changes points, keeping an undo step. A drag records one step for the whole gesture. */
  const change = (next: CalibrationPoint[], record = true) => {
    if (record && points) pushBounded(history.current, points, 100);
    setPoints(next);
    version.current++;
    onCalibration(null);
  };

  // Refit shortly after the points stop changing. Points loaded from disk are already fitted.
  const dirty = points !== null && calibration === null && points.length >= 4;
  useEffect(() => {
    if (!dirty || !points) return;
    const timer = window.setTimeout(() => save(points, false), 150);
    return () => window.clearTimeout(timer);
  }, [dirty, points, save]);

  const placed = new Set(points?.map((p) => p.point_id));
  const current = chosen ?? suggestPoint(defs, placed, skipped);
  const currentDef = defs.find((d) => d.id === current);

  const place = (id: string, px: number, py: number, record = true) => {
    const list = points ?? [];
    const point = { point_id: id, px, py };
    change(
      list.some((p) => p.point_id === id)
        ? list.map((p) => (p.point_id === id ? point : p))
        : [...list, point],
      record,
    );
    setSelected(id);
  };

  const down = ({ at, box }: FramePointer) => {
    if (!points || !still) return;
    const near = points
      .map((p) => ({
        p,
        d: Math.hypot((p.px - at[0]) * (box.width / video.width), (p.py - at[1]) * (box.height / video.height)),
      }))
      .sort((a, b) => a.d - b.d)[0];
    if (near && near.d <= GRAB_PX) {
      pushBounded(history.current, points, 100);
      dragging.current = near.p.point_id;
      setSelected(near.p.point_id);
    } else if (current) {
      place(current, at[0], at[1]);
      dragging.current = current;
      setChosen(null);
    }
  };

  const move = (pointer: FramePointer | null) => {
    setHover(pointer);
    if (pointer && dragging.current) place(dragging.current, pointer.at[0], pointer.at[1], false);
  };

  const undo = () => {
    const previous = history.current.pop();
    if (previous) change(previous, false);
  };

  const skip = () => {
    if (!current) return;
    setSkipped(new Set(skipped).add(current));
    setChosen(null);
  };

  const remove = () => {
    if (!points || !selected) return;
    change(points.filter((p) => p.point_id !== selected));
    setSelected(null);
  };

  const key = (e: KeyboardEvent) => {
    const arrow = ARROWS[e.key];
    const point = points?.find((p) => p.point_id === selected);
    if (arrow && point) {
      e.preventDefault();
      const step = e.shiftKey ? 10 : 1;
      const clamp = (v: number, max: number) => Math.min(Math.max(v, 0), max);
      place(
        point.point_id,
        clamp(point.px + arrow[0] * step, video.width),
        clamp(point.py + arrow[1] * step, video.height),
      );
    } else if (e.key === "Enter" && current) {
      place(current, video.width / 2, video.height / 2);
      setChosen(null);
    } else if (e.key === "Delete" || e.key === "Backspace") {
      remove();
    } else if (e.key === "z" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      undo();
    }
  };

  const result = calibration?.result;
  const draw = useCallback(
    (ctx: CanvasRenderingContext2D, surface: Size) => {
      if (result) drawCourtLines(ctx, result.lines, video, surface);
      points?.forEach((p) => {
        const [x, y] = toSurface([p.px, p.py], video, surface);
        const active = p.point_id === selected;
        ctx.strokeStyle = active ? "#ffffff" : COLOURS.you;
        ctx.lineWidth = active ? 2 : 1.5;
        ctx.beginPath();
        ctx.arc(x, y, 7, 0, Math.PI * 2);
        ctx.moveTo(x - 11, y);
        ctx.lineTo(x - 3, y);
        ctx.moveTo(x + 3, y);
        ctx.lineTo(x + 11, y);
        ctx.moveTo(x, y - 11);
        ctx.lineTo(x, y - 3);
        ctx.moveTo(x, y + 3);
        ctx.lineTo(x, y + 11);
        ctx.stroke();
      });
    },
    [result, points, selected, video],
  );

  const count = points?.length ?? 0;

  return (
    <div className="screen">
      <section className="panel media">
        <FrameCanvas
          video={video}
          image={still?.image ?? null}
          label="Video frame. Click the highlighted court intersection. Arrow keys move the selected point, Enter drops a point in the middle, Delete removes it."
          draw={draw}
          onDown={down}
          onMove={move}
          onUp={() => (dragging.current = null)}
          onKey={key}
          overlay={frameError && <Notice tone="error">{frameError}</Notice>}
        >
          {(box) =>
            still && hover ? <Loupe image={still.image} at={hover.at} video={video} box={box} /> : null
          }
        </FrameCanvas>
        <Scrubber
          value={t}
          duration={video.duration_s}
          shownTime={still?.time ?? null}
          loading={loading}
          onChange={setT}
        />
        <p className="muted small one-line" title="Drag a point to adjust it. Arrow keys move the selected point by 1 pixel, or 10 with Shift.">
          Scrub to a clear moment. Drag points or nudge them with the arrow keys (Shift for 10 px).
        </p>
      </section>

      <aside className="panel side">
        <div className="side-body">
          <h2>Mark the court</h2>
          <div className="instruction" aria-live="polite">
            {currentDef ? (
              <>
                <strong>Click: {currentDef.label}</strong>
                <span>{currentDef.instruction}</span>
              </>
            ) : (
              <span>No more points to suggest.</span>
            )}
          </div>
          <CourtDiagram
            defs={defs}
            placed={placed}
            current={current}
            onPick={(id) => {
              setChosen(id);
              setSkipped((old) => new Set([...old].filter((s) => s !== id)));
            }}
          />
          <p className="num">
            {count} {count === 1 ? "point" : "points"} placed
            {count < 4 ? `, ${4 - count} more needed` : count < 6 ? ". 6 or more is better" : ""}
          </p>
          <div className="row tight">
            <button type="button" onClick={skip} disabled={!current}>
              Skip point
            </button>
            <button type="button" onClick={undo} disabled={history.current.length === 0}>
              Undo
            </button>
            <button type="button" onClick={remove} disabled={!selected || !placed.has(selected)}>
              Remove
            </button>
            <button
              type="button"
              onClick={() => {
                setSkipped(new Set());
                change([]);
              }}
              disabled={count === 0}
            >
              Clear
            </button>
          </div>
          <p className="muted small">
            Out of frame or hidden? Skip it, or pick another on the diagram.
          </p>
          {error && <Notice tone="error">{error}</Notice>}
          {result && (
            <div aria-live="polite">
              {result.ok && <p className="small">{reading(result)}</p>}
              {result.warnings.map((w) => (
                <Notice key={w} tone="warn">
                  {w}
                </Notice>
              ))}
              {!result.ok && (
                <Notice tone="error">These points do not make a usable court. Adjust them.</Notice>
              )}
            </div>
          )}
        </div>
        <div className="side-foot">
          {result && result.rms_error_m !== null && (
            <p className="num fit" aria-live="polite">
              Fit error {(result.rms_error_m * 100).toFixed(1)} cm average
              {result.max_error_m !== null && `, ${(result.max_error_m * 100).toFixed(1)} cm worst`}
              {result.warnings.length > 0 && ". Check the warnings."}
            </p>
          )}
          {calibration?.confirmed ? (
            <>
              <p className="small">Court confirmed and saved.</p>
              <button type="button" className="primary" onClick={onContinue}>
                Next: click yourself
              </button>
            </>
          ) : (
            <>
              <p className="muted small">
                {result?.ok
                  ? "Check the green lines sit on the painted lines."
                  : result
                    ? "These points do not fit a court. Undo or drag them."
                    : count < 4
                      ? "Place at least 4 points to see the court lines."
                      : "Fitting the court lines..."}
              </p>
              <button
                type="button"
                className="primary"
                disabled={!result?.ok || fitting || !points}
                onClick={() => points && save(points, true)}
              >
                Lines match the court
              </button>
            </>
          )}
        </div>
      </aside>
    </div>
  );
}
