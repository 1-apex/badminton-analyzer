import { describe, expect, it } from "vitest";
import {
  hitsSomeone,
  COURT_LENGTH,
  COURT_WIDTH,
  courtSegments,
  courtToSurface,
  courtView,
  onCourt,
  toSurface,
  toVideo,
} from "./geometry";

describe("video coordinate scaling", () => {
  const video = { width: 1920, height: 1080 };

  it("scales full-frame pixels onto a smaller JPEG", () => {
    expect(toSurface([960, 540], video, { width: 960, height: 540 })).toEqual([480, 270]);
    expect(toSurface([1920, 1080], video, { width: 640, height: 360 })).toEqual([640, 360]);
  });

  it("maps a click on a displayed box back to full-frame pixels", () => {
    expect(toVideo(400, 225, { width: 800, height: 450 }, video)).toEqual([960, 540]);
  });

  it("clamps clicks to the frame", () => {
    expect(toVideo(-5, 999, { width: 800, height: 450 }, video)).toEqual([0, 1080]);
  });
});

describe("court to minimap", () => {
  const view = courtView({ width: 300, height: 600 }, 10);

  it("keeps the court's proportions", () => {
    const [x0, y0] = courtToSurface(0, 0, view);
    const [x1, y1] = courtToSurface(COURT_WIDTH, COURT_LENGTH, view);
    expect((x1 - x0) / (y0 - y1)).toBeCloseTo(COURT_WIDTH / COURT_LENGTH, 10);
  });

  it("puts the near baseline at the bottom and x left to right", () => {
    expect(courtToSurface(0, 0, view)[1]).toBeGreaterThan(courtToSurface(0, COURT_LENGTH, view)[1]);
    expect(courtToSurface(COURT_WIDTH, 0, view)[0]).toBeGreaterThan(courtToSurface(0, 0, view)[0]);
  });

  it("centres the court inside the padding", () => {
    const [x, y] = courtToSurface(COURT_WIDTH / 2, COURT_LENGTH / 2, view);
    expect(x).toBeCloseTo(150, 10);
    expect(y).toBeCloseTo(300, 10);
    for (const s of courtSegments()) {
      for (const p of [s.from, s.to]) {
        const [px, py] = courtToSurface(p[0], p[1], view);
        expect(px).toBeGreaterThanOrEqual(10 - 1e-9);
        expect(px).toBeLessThanOrEqual(290 + 1e-9);
        expect(py).toBeGreaterThanOrEqual(10 - 1e-9);
        expect(py).toBeLessThanOrEqual(590 + 1e-9);
      }
    }
  });
});

describe("onCourt", () => {
  it("allows the margin around the court and nothing beyond", () => {
    expect(onCourt([-0.9, 14.3])).toBe(true);
    expect(onCourt([8.5, 5])).toBe(false);
    expect(onCourt(null)).toBe(false);
  });
});

describe("hitsSomeone", () => {
  const on = { box: [100, 100, 150, 300] as [number, number, number, number], court_xy: [3, 3] as [number, number] };
  it("accepts a click on or just beside a player on the court", () => {
    expect(hitsSomeone([125, 200], [on])).toBe(true);
    expect(hitsSomeone([190, 200], [on])).toBe(true);
  });
  it("rejects a click on empty floor, or on someone off the court", () => {
    expect(hitsSomeone([201, 200], [on])).toBe(false);
    expect(hitsSomeone([125, 200], [{ ...on, court_xy: null }])).toBe(false);
  });
});
