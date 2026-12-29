import type { Gap } from "../types";

export interface Span {
  /** Position and size as fractions of the segment. */
  left: number;
  width: number;
}

export interface GapLabel {
  left: number;
  text: string;
}

export function span(start: number, end: number, from: number, to: number): Span {
  const length = Math.max(to - from, 1e-9);
  const clamp = (t: number) => Math.min(Math.max((t - from) / length, 0), 1);
  return { left: clamp(start), width: clamp(end) - clamp(start) };
}

/** Gap numbers for the timeline; neighbours too close to read share one label ("2-4"). */
export function gapLabels(gaps: Gap[], from: number, to: number, minApart = 0.05): GapLabel[] {
  const groups: { left: number; first: number; last: number }[] = [];
  gaps.forEach((gap, i) => {
    const { left } = span(gap.start_s, gap.end_s, from, to);
    const group = groups[groups.length - 1];
    if (group && left - group.left < minApart) group.last = i + 1;
    else groups.push({ left, first: i + 1, last: i + 1 });
  });
  return groups.map((g) => ({
    left: g.left,
    text: g.first === g.last ? `${g.first}` : `${g.first}-${g.last}`,
  }));
}

/** The tracked stretch around `t`, between its neighbouring gaps. Null inside a gap. */
export function trackedStretch(gaps: Gap[], from: number, to: number, t: number): [number, number] | null {
  if (t < from || t > to || gaps.some((g) => t >= g.start_s && t < g.end_s)) return null;
  const start = Math.max(from, ...gaps.filter((g) => g.end_s <= t).map((g) => g.end_s));
  const end = Math.min(to, ...gaps.filter((g) => g.start_s > t).map((g) => g.start_s));
  return [start, end];
}
