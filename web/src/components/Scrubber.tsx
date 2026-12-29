import { clock } from "../lib/format";

interface Props {
  value: number;
  duration: number;
  shownTime: number | null;
  loading: boolean;
  onChange: (t: number) => void;
}

export function Scrubber({ value, duration, shownTime, loading, onChange }: Props) {
  const max = Math.max(0, duration - 0.05);
  const step = (delta: number) => onChange(Math.min(max, Math.max(0, value + delta)));
  return (
    <div className="scrubber">
      <button type="button" onClick={() => step(-10)} aria-label="Back 10 seconds">
        -10 s
      </button>
      <button type="button" onClick={() => step(-1)} aria-label="Back 1 second">
        -1 s
      </button>
      <input
        type="range"
        min={0}
        max={max}
        step={0.1}
        value={value}
        aria-label="Time in video"
        aria-valuetext={clock(value, 1)}
        onChange={(e) => onChange(Number(e.target.value))}
      />
      <button type="button" onClick={() => step(1)} aria-label="Forward 1 second">
        +1 s
      </button>
      <button type="button" onClick={() => step(10)} aria-label="Forward 10 seconds">
        +10 s
      </button>
      <span className="num time">
        {clock(shownTime ?? value, 1)} / {clock(duration)}
        {loading ? " (loading)" : ""}
      </span>
    </div>
  );
}
