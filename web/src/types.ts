// Mirrors src/schemas/live.py. Keep the two in step.

export type ModelName = "fast" | "balanced";
export type BackendName = "auto" | "onnxruntime" | "openvino_cpu" | "openvino_gpu";
export type Role = "me" | "opponent" | "other";
export type RunStatus = "loading_models" | "running" | "paused" | "stopped" | "done" | "failed";
export type Point = [number, number];

export interface VideoInfo {
  id: string;
  name: string;
  path: string;
  width: number;
  height: number;
  duration_s: number;
  codec: string;
  avg_fps: number;
  is_vfr: boolean;
  rotation: number;
  is_demo: boolean;
}

export interface CourtPointDef {
  id: string;
  label: string;
  instruction: string;
  x: number;
  y: number;
}

export interface CalibrationPoint {
  point_id: string;
  px: number;
  py: number;
}

export interface CourtLine {
  name: string;
  points: Point[];
}

export interface CalibrationResult {
  ok: boolean;
  homography: number[][] | null;
  lines: CourtLine[];
  rms_error_m: number | null;
  max_error_m: number | null;
  held_out_error_m: number | null;
  warnings: string[];
}

export interface SavedCalibration {
  points: CalibrationPoint[];
  result: CalibrationResult;
  confirmed: boolean;
}

export interface RunConfig {
  start_s: number;
  end_s: number | null;
  sample_fps: number;
  model: ModelName;
  backend: BackendName;
  pause_on_end_change?: boolean;
}

export interface IdentityClick {
  t: number;
  px: number;
  py: number;
  /** The app followed the wrong person from here until this click. */
  wrong_from?: number;
}

export interface Person {
  box: [number, number, number, number];
  keypoints: [number, number, number][];
  role: Role;
  foot_px: Point | null;
  court_xy: Point | null;
  airborne: boolean;
}

export interface LiveStats {
  processed_frames: number;
  total_frames: number;
  process_fps: number;
  eta_s: number | null;
  me_tracked_pct: number;
  me_distance_m: number;
  me_speed_mps: number | null;
  decode_ms: number;
  detect_ms: number;
  pose_ms: number;
}

export interface LiveFrame {
  run_id: string;
  seq: number;
  t: number;
  people: Person[];
  stats: LiveStats;
  gap_reason: string | null;
  /** Absent means false. */
  needs_identity?: boolean;
}

export interface RunState {
  id: string;
  video_id: string;
  status: RunStatus;
  config: RunConfig;
  message: string | null;
  error: string | null;
  stats: LiveStats;
  backend_used: string | null;
  /** Absent means false. */
  clothing_too_alike?: boolean;
  ended_early_at_s?: number | null;
}

export interface TrackPoint {
  t: number;
  x: number;
  y: number;
  airborne: boolean;
}

export interface Gap {
  start_s: number;
  end_s: number;
  reason: string;
}

export interface RunResult {
  run_id: string;
  points: TrackPoint[];
  gaps: Gap[];
  distance_m: number;
  tracked_pct: number;
  heatmap: number[][];
  ended_early_at_s?: number | null;
}
