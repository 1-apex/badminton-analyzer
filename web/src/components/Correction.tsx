import { useCallback, useState } from "react";
import { removal, savedAt } from "../lib/correction";
import { drawYou } from "../lib/draw";
import { clock } from "../lib/format";
import { courtToPixel, toSurface, type Size } from "../lib/geometry";
import { useFrame } from "../lib/useFrame";
import type { TrackPoint, VideoInfo } from "../types";
import { FrameCanvas } from "./FrameCanvas";
import { Notice } from "./Notice";
import { ConfirmRemoval, MarkStatus } from "./RemovalNotes";

interface Props {
  video: VideoInfo;
  start: number;
  end: number;
  /** A stretch picked on the timeline, if any. */
  initial: [number, number] | null;
  busy: boolean;
  /** The saved "You" positions, the run's court mapping and the time between samples. */
  points: TrackPoint[];
  homography: number[][] | null;
  interval: number;
  /** `to` is null for "to the end". */
  onApply: (from: number, to: number | null) => void;
  onCancel: () => void;
}

/** Choose the stretch in which the app was following someone else. */
export function Correction(props: Props) {
  const { video, start, end, initial, busy, points, homography, interval, onApply, onCancel } = props;
  // Nothing is chosen until the owner sets it: a removal cannot be undone.
  const [from, setFrom] = useState<number | null>(initial?.[0] ?? null);
  const [to, setTo] = useState<number | null>(initial?.[1] ?? null);
  const [toEnd, setToEnd] = useState(false);
  const [confirming, setConfirming] = useState(false);
  // The frame follows whichever end is being adjusted.
  const [shown, setShown] = useState<"from" | "to">("from");
  const { still, error, loading } = useFrame(
    video.id,
    shown === "from" ? (from ?? start) : (to ?? end),
  );
  const mark = still ? savedAt(points, still.time, interval) : null;
  const draw = useCallback(
    (ctx: CanvasRenderingContext2D, surface: Size) => {
      if (!mark || !homography) return;
      const pixel = courtToPixel(homography, [mark.x, mark.y]);
      if (pixel) drawYou(ctx, toSurface(pixel, video, surface), mark.airborne);
    },
    [mark, homography, video],
  );

  const ready = from !== null && (toEnd || (to !== null && to > from));
  const summary = ready
    ? `${clock(from, 1)} to ${toEnd || to === null ? "the end" : clock(to, 1)} will become a gap.`
    : from !== null && to !== null
      ? "Set an end after the start."
      : "Set where the stretch starts and ends.";
  const cost = ready ? removal(points, from, toEnd ? null : to, interval) : null;

  function remove() {
    if (from === null || !cost) return;
    if (cost.confirm && !confirming) setConfirming(true);
    else onApply(from, toEnd ? null : to);
  }

  const row = (which: "from" | "to", label: string, chosen: number | null) => {
    const value = chosen ?? (which === "from" ? start : end);
    const set = (t: number) => {
      setConfirming(false);
      setShown(which);
      (which === "from" ? setFrom : setTo)(Math.min(end, Math.max(start, t)));
    };
    const off = which === "to" && toEnd;
    return (
      <div className="scrubber">
        <span className="scrub-label">{label}</span>
        <button type="button" disabled={off} onClick={() => set(value - 10)} aria-label={`${label}: 10 seconds earlier`}>
          -10 s
        </button>
        <button type="button" disabled={off} onClick={() => set(value - 1)} aria-label={`${label}: 1 second earlier`}>
          -1 s
        </button>
        <input
          type="range"
          min={start}
          max={end}
          step={0.1}
          value={value}
          disabled={off}
          aria-label={`${label} time`}
          aria-valuetext={clock(value, 1)}
          onChange={(e) => set(Number(e.target.value))}
          onFocus={() => setShown(which)}
        />
        <button type="button" disabled={off} onClick={() => set(value + 1)} aria-label={`${label}: 1 second later`}>
          +1 s
        </button>
        <button type="button" disabled={off} onClick={() => set(value + 10)} aria-label={`${label}: 10 seconds later`}>
          +10 s
        </button>
        <span className="num time">{off ? "end" : chosen === null ? "not set" : clock(value, 1)}</span>
      </div>
    );
  };

  return (
    <div className="correction">
      <h3>This was not me</h3>
      <p className="muted small">
        Choose the stretch in which the app was following someone else. Only that stretch is
        removed, and this cannot be undone.
      </p>
      <div className="correction-frame">
        <FrameCanvas
          video={video}
          image={still?.image ?? null}
          label={`Video frame at ${clock(still?.time ?? from ?? start, 1)}`}
          draw={draw}
          overlay={
            error ? (
              <Notice tone="error">{error}</Notice>
            ) : loading || !still ? (
              <Notice>Reading the frame...</Notice>
            ) : (
              <MarkStatus tracked={mark !== null} />
            )
          }
        />
      </div>
      {row("from", "From", from)}
      {row("to", "To", to)}
      <label className="check">
        <input
          type="checkbox"
          checked={toEnd}
          onChange={(e) => {
            setConfirming(false);
            setToEnd(e.target.checked);
            setShown(e.target.checked ? "from" : "to");
          }}
        />
        To the end
      </label>
      <p className="num" role="status">
        {summary}
      </p>
      {confirming && cost ? (
        <ConfirmRemoval removal={cost} busy={busy} onConfirm={remove} onKeep={() => setConfirming(false)} />
      ) : (
        <div className="row tight">
          <button type="button" className="danger" disabled={busy || !ready} onClick={remove}>
            Remove this stretch
          </button>
          <button type="button" onClick={onCancel}>
            Cancel
          </button>
        </div>
      )}
    </div>
  );
}
