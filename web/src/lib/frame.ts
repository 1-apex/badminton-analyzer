import type { LiveFrame } from "../types";

export interface DecodedFrame {
  frame: LiveFrame;
  jpeg: Uint8Array<ArrayBuffer>;
}

/** Binary live message: 4-byte big-endian header length, LiveFrame JSON, then the JPEG. */
export function decodeFrame(buffer: ArrayBuffer): DecodedFrame {
  if (buffer.byteLength < 4) throw new Error("Live frame is shorter than its length prefix.");
  const length = new DataView(buffer).getUint32(0, false);
  if (4 + length > buffer.byteLength) throw new Error("Live frame header is truncated.");
  const json = new TextDecoder().decode(new Uint8Array(buffer, 4, length));
  return { frame: JSON.parse(json) as LiveFrame, jpeg: new Uint8Array(buffer, 4 + length) };
}
