import { describe, expect, it } from "vitest";
import { gapLabels, span, trackedStretch } from "./timeline";

const gap = (start_s: number, end_s: number) => ({ start_s, end_s, reason: "" });

describe("timeline", () => {
  it("places a gap inside the segment and clips what is outside", () => {
    expect(span(70, 80, 60, 100)).toEqual({ left: 0.25, width: 0.25 });
    expect(span(50, 110, 60, 100)).toEqual({ left: 0, width: 1 });
  });

  it("joins labels that would overlap", () => {
    const labels = gapLabels([gap(10, 11), gap(50, 51), gap(51, 52), gap(52, 53)], 0, 100);
    expect(labels.map((l) => l.text)).toEqual(["1", "2-4"]);
  });
});

describe("trackedStretch", () => {
  const gaps = [
    { start_s: 5, end_s: 8, reason: "" },
    { start_s: 20, end_s: 22, reason: "" },
  ];
  it("runs from the gap before to the gap after", () => {
    expect(trackedStretch(gaps, 0, 30, 12)).toEqual([8, 20]);
    expect(trackedStretch(gaps, 0, 30, 2)).toEqual([0, 5]);
    expect(trackedStretch(gaps, 0, 30, 25)).toEqual([22, 30]);
  });
  it("is nothing inside a gap or outside the segment", () => {
    expect(trackedStretch(gaps, 0, 30, 6)).toBeNull();
    expect(trackedStretch(gaps, 0, 30, 31)).toBeNull();
  });
});
