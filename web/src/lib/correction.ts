import type { TrackPoint } from "../types";

/** The saved sample nearest `t`, only if it is within one sample interval. Never interpolated. */
export function savedAt(points: TrackPoint[], t: number, interval: number): TrackPoint | null {
  let best: TrackPoint | null = null;
  for (const point of points) {
    if (!best || Math.abs(point.t - t) < Math.abs(best.t - t)) best = point;
  }
  return best && Math.abs(best.t - t) <= interval + 1e-6 ? best : null;
}

export interface Removal {
  removedS: number;
  trackedS: number;
  /** More than half of the tracked time would go. */
  confirm: boolean;
}

/** What removing `from` to `to` (null: to the end) takes out of the tracked time. */
export function removal(points: TrackPoint[], from: number, to: number | null, interval: number): Removal {
  const upTo = to ?? Infinity;
  const inside = points.filter((p) => p.t >= from - 1e-6 && p.t <= upTo + 1e-6).length;
  return {
    removedS: inside * interval,
    trackedS: points.length * interval,
    confirm: inside * 2 > points.length,
  };
}
