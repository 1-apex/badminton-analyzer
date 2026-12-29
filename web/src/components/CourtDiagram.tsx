import { COURT_LENGTH, COURT_WIDTH, NET_Y, courtSegments } from "../lib/geometry";
import type { CourtPointDef } from "../types";

interface Props {
  defs: CourtPointDef[];
  placed: Set<string>;
  current: string | null;
  onPick: (id: string) => void;
}

const PAD = 0.6;

export function CourtDiagram({ defs, placed, current, onPick }: Props) {
  const flip = (y: number) => COURT_LENGTH - y;
  return (
    <svg
      className="court-diagram"
      viewBox={`${-PAD} ${-PAD} ${COURT_WIDTH + 2 * PAD} ${COURT_LENGTH + 2 * PAD}`}
      role="group"
      aria-label="Court diagram, far baseline at the top. Choose which intersection to click."
    >
      <rect x={0} y={0} width={COURT_WIDTH} height={COURT_LENGTH} className="court-floor" />
      {courtSegments().map((s, i) => (
        <line
          key={i}
          x1={s.from[0]}
          y1={flip(s.from[1])}
          x2={s.to[0]}
          y2={flip(s.to[1])}
          className={s.faint ? "court-line faint" : "court-line"}
        />
      ))}
      <line x1={-0.25} x2={COURT_WIDTH + 0.25} y1={NET_Y} y2={NET_Y} className="court-net" />
      <text x={COURT_WIDTH / 2} y={-0.18} className="court-text">
        Far end
      </text>
      <text x={COURT_WIDTH / 2} y={COURT_LENGTH + 0.45} className="court-text">
        Near end (camera)
      </text>
      {defs.map((def) => {
        const state = def.id === current ? "current" : placed.has(def.id) ? "placed" : "open";
        return (
          <g
            key={def.id}
            className={`court-point ${state}`}
            role="button"
            tabIndex={0}
            aria-pressed={def.id === current}
            aria-label={`${def.label}${placed.has(def.id) ? ", placed" : ""}`}
            onClick={() => onPick(def.id)}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onPick(def.id);
              }
            }}
          >
            <title>{def.label}</title>
            <circle cx={def.x} cy={flip(def.y)} r={0.38} className="hit" />
            <circle cx={def.x} cy={flip(def.y)} r={state === "current" ? 0.26 : 0.17} className="dot" />
            {placed.has(def.id) && (
              <path
                d={`M ${def.x - 0.09} ${flip(def.y)} l 0.06 0.07 l 0.12 -0.14`}
                className="tick"
              />
            )}
          </g>
        );
      })}
    </svg>
  );
}
