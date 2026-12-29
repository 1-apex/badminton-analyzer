import { useEffect, useRef } from "react";
import { COLOURS } from "../lib/draw";
import type { Size } from "../lib/geometry";
import type { Point } from "../types";

const SIZE = 168;
const ZOOM = 5;

/** Magnified view of the frame around a point given in full-frame video pixels. */
export function Loupe({ image, at, video, box }: {
  image: ImageBitmap;
  at: Point;
  video: Size;
  box: Size;
}) {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const ctx = ref.current?.getContext("2d");
    if (!ctx) return;
    const sx = (at[0] * image.width) / video.width;
    const sy = (at[1] * image.height) / video.height;
    // Source pixels covered: ZOOM times the on-screen magnification of the displayed frame.
    const span = (SIZE / ZOOM) * (image.width / box.width);
    ctx.fillStyle = COLOURS.ink;
    ctx.fillRect(0, 0, SIZE, SIZE);
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(image, sx - span / 2, sy - span / 2, span, span, 0, 0, SIZE, SIZE);
    ctx.strokeStyle = COLOURS.you;
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (const [x1, y1, x2, y2] of [[0, 1, 0.42, 1], [1.58, 1, 2, 1], [1, 0, 1, 0.42], [1, 1.58, 1, 2]] as const) {
      ctx.moveTo((x1 * SIZE) / 2, (y1 * SIZE) / 2);
      ctx.lineTo((x2 * SIZE) / 2, (y2 * SIZE) / 2);
    }
    ctx.stroke();
  }, [image, at, video.width, video.height, box.width]);

  const px = (at[0] * box.width) / video.width;
  const py = (at[1] * box.height) / video.height;
  const left = px + 24 + SIZE > box.width ? px - 24 - SIZE : px + 24;
  const top = Math.min(Math.max(py - SIZE / 2, 0), Math.max(0, box.height - SIZE));
  return <canvas ref={ref} className="loupe" width={SIZE} height={SIZE} style={{ left, top }} aria-hidden />;
}
