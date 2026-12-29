import type { LiveFrame, RunState } from "../types";
import { decodeFrame } from "./frame";

export interface LivePicture {
  frame: LiveFrame;
  image: ImageBitmap;
}

interface Handlers {
  onState: (state: RunState) => void;
  onPicture: (picture: LivePicture) => void;
  onConnection: (connected: boolean) => void;
  onError: (message: string) => void;
}

/**
 * Follows one run over WebSocket, reconnecting until closed. Only the newest frame waits for
 * decoding, and one is decoded at a time, so frames can never arrive out of order.
 */
export function followRun(runId: string, handlers: Handlers): () => void {
  let socket: WebSocket | null = null;
  let retry: number | undefined;
  let closed = false;
  let waiting: ArrayBuffer | null = null;
  let decoding = false;

  async function decodeLatest(): Promise<void> {
    if (decoding) return;
    decoding = true;
    while (waiting && !closed) {
      const buffer = waiting;
      waiting = null;
      try {
        const { frame, jpeg } = decodeFrame(buffer);
        const image = await createImageBitmap(new Blob([jpeg], { type: "image/jpeg" }));
        if (!closed) handlers.onPicture({ frame, image });
      } catch (error) {
        handlers.onError(`A live frame could not be shown: ${String(error)}`);
      }
    }
    decoding = false;
  }

  function connect(): void {
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    socket = new WebSocket(`${scheme}://${location.host}/api/runs/${encodeURIComponent(runId)}/live`);
    socket.binaryType = "arraybuffer";
    socket.onopen = () => handlers.onConnection(true);
    socket.onmessage = (event: MessageEvent<string | ArrayBuffer>) => {
      if (typeof event.data === "string") {
        handlers.onState(JSON.parse(event.data) as RunState);
      } else {
        waiting = event.data;
        void decodeLatest();
      }
    };
    socket.onclose = () => {
      if (closed) return;
      handlers.onConnection(false);
      retry = window.setTimeout(connect, 1000);
    };
  }

  connect();
  return () => {
    closed = true;
    window.clearTimeout(retry);
    socket?.close();
  };
}
