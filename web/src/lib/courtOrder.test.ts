import { describe, expect, it } from "vitest";
import type { CourtPointDef } from "../types";
import { hullArea, suggestPoint } from "./courtOrder";

const def = (id: string, x: number, y: number): CourtPointDef => ({
  id,
  label: id,
  instruction: "",
  x,
  y,
});

// Listed near-left first, as the engine lists them.
const DEFS = [
  def("near_left_corner", 0, 0),
  def("near_left_singles_baseline", 0.46, 0),
  def("near_left_singles_short", 0.46, 4.72),
  def("near_right_corner", 6.1, 0),
  def("near_right_singles_short", 5.64, 4.72),
  def("far_left_corner", 0, 13.4),
  def("far_left_singles_baseline", 0.46, 13.4),
  def("far_left_singles_short", 0.46, 8.68),
  def("far_right_corner", 6.1, 13.4),
  def("far_right_singles_short", 5.64, 8.68),
  def("net_left", 0, 6.7),
  def("net_right", 6.1, 6.7),
];

function run(count: number, skip: string[] = []): string[] {
  const placed: string[] = [];
  while (placed.length < count) {
    const next = suggestPoint(DEFS, new Set(placed), new Set(skip));
    if (!next) break;
    placed.push(next);
  }
  return placed;
}

describe("court point order", () => {
  it("asks for the outer corners, then the service lines, then the net", () => {
    expect(run(10)).toEqual([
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
    ]);
  });

  it("replaces a skipped corner with the point that keeps the spread widest", () => {
    const order = run(4, ["far_left_corner"]);
    // The diagonal first, as it spreads two points furthest.
    expect(order.slice(0, 3)).toEqual(["near_left_corner", "far_right_corner", "near_right_corner"]);
    expect(order[3]).toBe("far_left_singles_baseline");
  });

  it("starts with the far side of the court when the first corner is skipped", () => {
    const [first, second] = run(2, ["near_left_corner"]);
    expect(first).toBe("near_right_corner");
    expect(second).toBe("far_left_corner");
  });

  it("returns nothing when everything is placed or skipped", () => {
    expect(suggestPoint(DEFS, new Set(), new Set(DEFS.map((d) => d.id)))).toBeNull();
  });

  it("measures hull area", () => {
    expect(hullArea([def("a", 0, 0), def("b", 2, 0), def("c", 2, 3), def("d", 0, 3)])).toBe(6);
  });
});
