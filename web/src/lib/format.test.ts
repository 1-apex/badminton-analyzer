import { describe, expect, it } from "vitest";
import { clock } from "./format";

describe("clock", () => {
  it("formats minutes and hours without rolling over to 60 seconds", () => {
    expect(clock(75.4, 1)).toBe("1:15.4");
    expect(clock(59.96, 1)).toBe("1:00.0");
    expect(clock(3725)).toBe("1:02:05");
  });
});
