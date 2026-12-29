import type { Point } from "../types";

export const COURT_WIDTH = 6.1;
export const COURT_LENGTH = 13.4;
export const NET_Y = 6.7;
export const SINGLES_INSET = 0.46;
export const SHORT_SERVICE = 1.98;
export const LONG_SERVICE_INSET = 0.76;
export const CELL_M = 0.5;

/** How far outside the lines the engine still counts someone as on your court. */
export const COURT_MARGIN = 1;

export function onCourt(xy: Point | null): boolean {
  if (!xy) return false;
  const [x, y] = xy;
  return (
    x >= -COURT_MARGIN && x <= COURT_WIDTH + COURT_MARGIN &&
    y >= -COURT_MARGIN && y <= COURT_LENGTH + COURT_MARGIN
  );
}

/** Whether a click lands on, or right beside, someone on your court. Same reach as the engine. */
export function hitsSomeone(
  p: Point,
  people: { box: [number, number, number, number]; court_xy: Point | null }[],
): boolean {
  return people.some(({ box: [x1, y1, x2, y2], court_xy }) => {
    const outside = Math.hypot(
      Math.max(x1 - p[0], 0, p[0] - x2),
      Math.max(y1 - p[1], 0, p[1] - y2),
    );
    return onCourt(court_xy) && outside <= 0.25 * (y2 - y1);
  });
}

/** Court metres to video pixels, undoing the stored pixel-to-court mapping. Null behind the camera. */
export function courtToPixel(homography: number[][], [x, y]: Point): Point | null {
  const [a = 0, b = 0, c = 0, d = 0, e = 0, f = 0, g = 0, h = 0, i = 0] = homography.flat();
  const det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g);
  if (det === 0) return null;
  const u = ((e * i - f * h) * x + (c * h - b * i) * y + (b * f - c * e)) / det;
  const v = ((f * g - d * i) * x + (a * i - c * g) * y + (c * d - a * f)) / det;
  const w = ((d * h - e * g) * x + (b * g - a * h) * y + (a * e - b * d)) / det;
  return w > 1e-9 ? [u / w, v / w] : null;
}

export interface Size {
  width: number;
  height: number;
}

/** Full-frame video pixels to pixels of a surface showing the same frame at another size. */
export function toSurface(p: Point, video: Size, surface: Size): Point {
  return [(p[0] * surface.width) / video.width, (p[1] * surface.height) / video.height];
}

/** A position on an element's box (CSS pixels) back to full-frame video pixels, clamped. */
export function toVideo(x: number, y: number, box: Size, video: Size): Point {
  const clamp = (v: number, max: number) => Math.min(Math.max(v, 0), max);
  return [
    clamp((x * video.width) / box.width, video.width),
    clamp((y * video.height) / box.height, video.height),
  ];
}

export interface CourtView {
  /** Pixels per metre, the same on both axes so the court keeps its proportions. */
  scale: number;
  left: number;
  top: number;
}

/** Largest correctly proportioned court that fits the surface, centred. */
export function courtView(surface: Size, pad: number): CourtView {
  const scale = Math.min(
    (surface.width - 2 * pad) / COURT_WIDTH,
    (surface.height - 2 * pad) / COURT_LENGTH,
  );
  return {
    scale,
    left: (surface.width - COURT_WIDTH * scale) / 2,
    top: (surface.height - COURT_LENGTH * scale) / 2,
  };
}

/** Court metres to surface pixels. The near baseline (y = 0) is at the bottom. */
export function courtToSurface(x: number, y: number, view: CourtView): Point {
  return [view.left + x * view.scale, view.top + (COURT_LENGTH - y) * view.scale];
}

export interface Segment {
  from: Point;
  to: Point;
  faint?: boolean;
}

/** The painted lines of a badminton court, in court metres. */
export function courtSegments(): Segment[] {
  const w = COURT_WIDTH;
  const l = COURT_LENGTH;
  const across = (y: number): Segment => ({ from: [0, y], to: [w, y] });
  const along = (x: number, y0 = 0, y1 = l): Segment => ({ from: [x, y0], to: [x, y1] });
  return [
    across(0),
    across(l),
    along(0),
    along(w),
    along(SINGLES_INSET),
    along(w - SINGLES_INSET),
    across(NET_Y - SHORT_SERVICE),
    across(NET_Y + SHORT_SERVICE),
    { ...across(LONG_SERVICE_INSET), faint: true },
    { ...across(l - LONG_SERVICE_INSET), faint: true },
    along(w / 2, 0, NET_Y - SHORT_SERVICE),
    along(w / 2, NET_Y + SHORT_SERVICE, l),
  ];
}
