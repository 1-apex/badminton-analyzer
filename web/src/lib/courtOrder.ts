import type { CourtPointDef } from "../types";

// Well spread first: a fit from points bunched in one corner is poor everywhere else.
export const PRIORITY = [
  "near_left_corner",
  "near_right_corner",
  "far_right_corner",
  "far_left_corner",
  "near_left_singles_short",
  "near_right_singles_short",
  "far_right_singles_short",
  "far_left_singles_short",
  "net_left",
  "net_right",
  "near_centre_short",
  "far_centre_short",
  "near_centre_baseline",
  "far_centre_baseline",
];

type XY = { x: number; y: number };

/** Area of the convex hull (monotone chain). */
export function hullArea(points: XY[]): number {
  if (points.length < 3) return 0;
  const sorted = [...points].sort((a, b) => a.x - b.x || a.y - b.y);
  const cross = (o: XY, a: XY, b: XY) => (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x);
  const half = (list: XY[]) => {
    const out: XY[] = [];
    for (const p of list) {
      while (out.length > 1 && cross(out[out.length - 2]!, out[out.length - 1]!, p) <= 0) out.pop();
      out.push(p);
    }
    out.pop();
    return out;
  };
  const hull = [...half(sorted), ...half([...sorted].reverse())];
  let twice = 0;
  hull.forEach((p, i) => {
    const q = hull[(i + 1) % hull.length]!;
    twice += p.x * q.y - q.x * p.y;
  });
  return Math.abs(twice) / 2;
}

const rank = (id: string) => {
  const i = PRIORITY.indexOf(id);
  return i < 0 ? PRIORITY.length : i;
};

/**
 * The court point to ask for next. Follows the priority order; once a point has been
 * skipped, picks whichever open point best widens the spread of those already placed.
 */
export function suggestPoint(
  defs: CourtPointDef[],
  placed: ReadonlySet<string>,
  skipped: ReadonlySet<string>,
): string | null {
  const open = defs
    .filter((d) => !placed.has(d.id) && !skipped.has(d.id))
    .sort((a, b) => rank(a.id) - rank(b.id));
  if (skipped.size === 0) return open[0]?.id ?? null;
  const have = defs.filter((d) => placed.has(d.id));
  const spread = (d: CourtPointDef) => ({
    area: hullArea([...have, d]),
    nearest: have.length ? Math.min(...have.map((p) => Math.hypot(p.x - d.x, p.y - d.y))) : 0,
  });
  let best: { id: string; area: number; nearest: number } | null = null;
  for (const d of open) {
    const s = spread(d);
    const wider =
      !best ||
      s.area > best.area + 1e-9 ||
      (Math.abs(s.area - best.area) <= 1e-9 && s.nearest > best.nearest + 1e-9);
    if (wider) best = { id: d.id, ...s };
  }
  return best?.id ?? null;
}
