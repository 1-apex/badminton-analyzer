import { describe, expect, it } from "vitest";
import { decodeFrame } from "./frame";

function encode(header: unknown, jpeg: number[]): ArrayBuffer {
  const json = new TextEncoder().encode(JSON.stringify(header));
  const out = new Uint8Array(4 + json.length + jpeg.length);
  new DataView(out.buffer).setUint32(0, json.length, false);
  out.set(json, 4);
  out.set(jpeg, 4 + json.length);
  return out.buffer;
}

describe("decodeFrame", () => {
  it("splits the header from the JPEG byte for byte", () => {
    const header = { run_id: "r1", seq: 7, t: 1.25, gap_reason: "Nobody on your side é" };
    const decoded = decodeFrame(encode(header, [0xff, 0xd8, 0x00, 0xff, 0xd9]));
    expect(decoded.frame).toEqual(header);
    expect(Array.from(decoded.jpeg)).toEqual([0xff, 0xd8, 0x00, 0xff, 0xd9]);
  });

  it("reads the length as big-endian", () => {
    const bytes = new Uint8Array([0, 0, 0, 2, 0x7b, 0x7d, 0xab]);
    const decoded = decodeFrame(bytes.buffer);
    expect(decoded.frame).toEqual({});
    expect(Array.from(decoded.jpeg)).toEqual([0xab]);
  });

  it("rejects truncated messages", () => {
    expect(() => decodeFrame(new Uint8Array([0, 0]).buffer)).toThrow(/shorter/);
    expect(() => decodeFrame(new Uint8Array([0, 0, 0, 9, 1]).buffer)).toThrow(/truncated/);
  });
});
