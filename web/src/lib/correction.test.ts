import { describe, expect, it } from "vitest";
import { removal, savedAt } from "./correction";
import { courtToPixel } from "./geometry";

const points = [0, 0.1, 0.2, 0.3, 2.0].map((t) => ({ t, x: t, y: 1, airborne: false }));

describe("savedAt", () => {
  it("takes the nearest sample within one interval", () => {
    expect(savedAt(points, 0.14, 0.1)?.t).toBe(0.1);
    expect(savedAt(points, 0.39, 0.1)?.t).toBe(0.3);
  });
  it("is nothing further than one interval from any sample", () => {
    expect(savedAt(points, 1.0, 0.1)).toBeNull();
    expect(savedAt(points, 2.2, 0.1)).toBeNull();
    expect(savedAt([], 0, 0.1)).toBeNull();
  });
});

describe("removal", () => {
  it("asks for confirmation only above half of the tracked time", () => {
    expect(removal(points, 0, 0.1, 0.1).confirm).toBe(false);
    expect(removal(points, 0, 0.2, 0.1).confirm).toBe(true);
    expect(removal(points, 0.25, null, 0.1).confirm).toBe(false);
  });
  it("counts tracked samples, not clock time, so gaps do not count", () => {
    const all = removal(points, 0, null, 0.1);
    expect(all.removedS).toBeCloseTo(0.5);
    expect(all.trackedS).toBeCloseTo(0.5);
  });
});

describe("courtToPixel", () => {
  it("undoes the pixel-to-court mapping", () => {
    // court = pixel / 100, shifted by (1, 2)
    const h = [[0.01, 0, 1], [0, 0.01, 2], [0, 0, 1]];
    const pixel = courtToPixel(h, [3, 5]);
    expect(pixel?.[0]).toBeCloseTo(200);
    expect(pixel?.[1]).toBeCloseTo(300);
  });
});
