import type { Point, TrackPoint } from "../types";

/** Appends to a buffer, discarding the oldest entries beyond `limit`. */
export function pushBounded<T>(buffer: T[], item: T, limit: number): void {
  buffer.push(item);
  if (buffer.length > limit) buffer.splice(0, buffer.length - limit);
}

export interface TrailPoint {
  t: number;
  xy: Point;
  /** True when this point must not be joined to the one before it. */
  breakBefore: boolean;
}

/**
 * Splits a track into unbroken pieces. A piece ends at an airborne point or where time
 * jumps, so lost tracking is never drawn as a straight line.
 */
export function pathPieces(points: TrackPoint[], maxStepS: number): TrackPoint[][] {
  const pieces: TrackPoint[][] = [];
  let current: TrackPoint[] = [];
  let last: TrackPoint | undefined;
  for (const point of points) {
    const broken = point.airborne || (last !== undefined && point.t - last.t > maxStepS);
    if (broken && current.length > 0) {
      pieces.push(current);
      current = [];
    }
    if (!point.airborne) current.push(point);
    last = point;
  }
  if (current.length > 0) pieces.push(current);
  return pieces;
}
