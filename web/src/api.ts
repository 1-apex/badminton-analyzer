import type {
  CalibrationResult,
  CalibrationPoint,
  CourtPointDef,
  IdentityClick,
  RunConfig,
  RunResult,
  RunState,
  SavedCalibration,
  VideoInfo,
} from "./types";

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

const UNREACHABLE =
  "Cannot reach the app server. Check that `uv run badminton` is still running.";

async function send(url: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(url, init);
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(UNREACHABLE, 0);
  }
  if (!response.ok) {
    throw new ApiError(detailOf(await response.text(), response.status), response.status);
  }
  return response;
}

function detailOf(body: string, status: number): string {
  try {
    const detail = (JSON.parse(body) as { detail?: unknown }).detail;
    if (typeof detail === "string") return detail;
  } catch {
    // Not JSON: fall through to the generic message.
  }
  return `The server returned an error (${status}).`;
}

async function json<T>(url: string, body?: unknown, method?: string): Promise<T> {
  const init: RequestInit = { method: method ?? (body === undefined ? "GET" : "POST") };
  if (body !== undefined) {
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(body);
  }
  return (await (await send(url, init)).json()) as T;
}

const video = (id: string) => `/api/videos/${encodeURIComponent(id)}`;
const run = (id: string) => `/api/runs/${encodeURIComponent(id)}`;

export const api = {
  videos: () => json<VideoInfo[]>("/api/videos"),
  openPath: (path: string) => json<VideoInfo>("/api/videos/open", { path }),
  /** Opens the file dialog on this computer. Null when the owner cancels. */
  browse: () => json<VideoInfo | null>("/api/videos/browse", {}),
  courtPoints: () => json<CourtPointDef[]>("/api/court/points"),
  calibration: (videoId: string) =>
    json<SavedCalibration | null>(`${video(videoId)}/calibration`),
  calibrate: (videoId: string, points: CalibrationPoint[], confirmed: boolean) =>
    json<SavedCalibration>(`${video(videoId)}/calibration`, { points, confirmed }),
  startRun: (videoId: string, config: RunConfig, identity: IdentityClick) =>
    json<RunState>(`${video(videoId)}/runs`, { config, identity }),
  runs: () => json<RunState[]>("/api/runs"),
  run: (id: string) => json<RunState>(run(id)),
  control: (id: string, action: "pause" | "resume" | "stop") =>
    json<RunState>(`${run(id)}/${action}`, undefined, "POST"),
  identity: (id: string, click: IdentityClick) => json<RunState>(`${run(id)}/identity`, click),
  runCalibration: (id: string) => json<CalibrationResult>(`${run(id)}/calibration`),
  correct: (id: string, from_s: number, to_s: number | null) =>
    json<RunResult>(`${run(id)}/correction`, { from_s, to_s }),
  pauseOrigin: (id: string) => json<{ by_user: boolean }>(`${run(id)}/pause-origin`),
  heatmap: (id: string) => json<number[][]>(`${run(id)}/heatmap`),
  result: (id: string) => json<RunResult>(`${run(id)}/result`),

  async frame(videoId: string, t: number, signal: AbortSignal) {
    const response = await send(`${video(videoId)}/frame?t=${t.toFixed(3)}`, { signal });
    const time = Number(response.headers.get("X-Frame-Time") ?? t);
    return { blob: await response.blob(), time };
  },

  /** XMLHttpRequest because fetch cannot report upload progress. */
  upload(file: File, onProgress: (fraction: number) => void): Promise<VideoInfo> {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", `/api/videos/upload?name=${encodeURIComponent(file.name)}`);
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable) onProgress(event.loaded / event.total);
      };
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) resolve(JSON.parse(xhr.responseText) as VideoInfo);
        else reject(new ApiError(detailOf(xhr.responseText, xhr.status), xhr.status));
      };
      xhr.onerror = () => reject(new ApiError(UNREACHABLE, 0));
      xhr.send(file);
    });
  },
};

export function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
