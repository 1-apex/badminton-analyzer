import { describe, expect, it } from "vitest";
import { pathPieces, pushBounded } from "./history";

describe("pushBounded", () => {
  it("never grows past the limit and keeps the newest", () => {
    const buffer: number[] = [];
    for (let i = 0; i < 50; i++) pushBounded(buffer, i, 3);
    expect(buffer).toEqual([47, 48, 49]);
  });
});

describe("pathPieces", () => {
  const p = (t: number, airborne = false) => ({ t, x: t, y: t, airborne });

  it("breaks at time jumps and drops airborne points", () => {
    const pieces = pathPieces([p(0), p(0.1), p(0.2, true), p(0.3), p(2)], 0.25);
    expect(pieces.map((piece) => piece.map((q) => q.t))).toEqual([[0, 0.1], [0.3], [2]]);
  });
});
