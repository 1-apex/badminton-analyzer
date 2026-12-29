import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";
import { fitCanvas } from "../lib/draw";
import { toVideo, type Size } from "../lib/geometry";
import type { Point } from "../types";

export interface FramePointer {
  /** Full-frame video pixels. */
  at: Point;
  /** Displayed size of the frame in CSS pixels. */
  box: Size;
}

interface Props {
  video: Size;
  image: ImageBitmap | null;
  label: string;
  draw: (ctx: CanvasRenderingContext2D, surface: Size) => void;
  onDown?: (p: FramePointer) => void;
  onMove?: (p: FramePointer | null) => void;
  onUp?: () => void;
  onKey?: (e: KeyboardEvent<HTMLCanvasElement>, box: Size) => void;
  children?: (box: Size) => ReactNode;
  /** Notices and prompts laid over the frame, so they never push it around. */
  overlay?: ReactNode;
}

/** A video frame on a canvas with overlays, keeping the video's aspect ratio. */
export function FrameCanvas(props: Props) {
  const { video, image, draw } = props;
  const ref = useRef<HTMLCanvasElement>(null);
  const [box, setBox] = useState<Size>({ width: 1, height: 1 });

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    const observer = new ResizeObserver(() =>
      setBox({ width: canvas.clientWidth || 1, height: canvas.clientHeight || 1 }),
    );
    observer.observe(canvas);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;
    const size = fitCanvas(canvas);
    ctx.clearRect(0, 0, size.width, size.height);
    if (image) ctx.drawImage(image, 0, 0, size.width, size.height);
    draw(ctx, size);
  }, [image, draw, box]);

  const pointer = (e: PointerEvent<HTMLCanvasElement>): FramePointer => {
    const rect = e.currentTarget.getBoundingClientRect();
    const size = { width: rect.width, height: rect.height };
    return { at: toVideo(e.clientX - rect.left, e.clientY - rect.top, size, video), box: size };
  };

  return (
    <div className="stage-area">
      <div className="stage" style={{ "--aspect": video.width / video.height } as React.CSSProperties}>
        <canvas
          ref={ref}
          tabIndex={0}
          aria-label={props.label}
          onPointerDown={(e) => {
            if (e.button !== 0) return;
            e.currentTarget.focus();
            e.currentTarget.setPointerCapture(e.pointerId);
            props.onDown?.(pointer(e));
          }}
          onPointerMove={(e) => props.onMove?.(pointer(e))}
          onPointerLeave={() => props.onMove?.(null)}
          onPointerUp={() => props.onUp?.()}
          onKeyDown={(e) => props.onKey?.(e, box)}
        />
        {props.children?.(box)}
      </div>
      {props.overlay && <div className="stage-overlay">{props.overlay}</div>}
    </div>
  );
}

export const ARROWS: Record<string, Point> = {
  ArrowLeft: [-1, 0],
  ArrowRight: [1, 0],
  ArrowUp: [0, -1],
  ArrowDown: [0, 1],
};
