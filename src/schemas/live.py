"""Data shapes shared by the engine, the API and the web UI (PLAN.md, Phase 0A contract).

Pixels are full-size frame pixels after rotation, origin top-left. Court metres: ``x`` 0 to
6.10 left to right, ``y`` 0 (near baseline) to 13.40 (far baseline), net at 6.70. ``t`` is
seconds from the first frame, from real PTS.
"""

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

ModelName = Literal["fast", "balanced"]
BackendName = Literal["auto", "onnxruntime", "openvino_cpu", "openvino_gpu"]
Role = Literal["me", "opponent", "other"]
RunStatus = Literal["loading_models", "running", "paused", "stopped", "done", "failed"]

Point = tuple[float, float]
Keypoint = tuple[float, float, float]
NonNegative = Annotated[float, Field(ge=0)]
Positive = Annotated[float, Field(gt=0)]
Percent = Annotated[float, Field(ge=0, le=100)]


class Model(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)


class VideoInfo(Model):
    id: str
    name: str
    path: str
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    duration_s: NonNegative
    codec: str
    avg_fps: NonNegative
    is_vfr: bool
    rotation: int
    is_demo: bool


class CourtPointDef(Model):
    id: str
    label: str
    instruction: str
    x: float
    y: float


class CalibrationPoint(Model):
    point_id: str
    px: float
    py: float


class CourtLine(Model):
    name: str
    points: list[Point]


class CalibrationResult(Model):
    ok: bool
    homography: list[list[float]] | None
    lines: list[CourtLine]
    rms_error_m: float | None
    max_error_m: float | None
    held_out_error_m: float | None
    warnings: list[str]


class RunConfig(Model):
    start_s: NonNegative = 0.0
    end_s: float | None = None
    sample_fps: Positive = 10.0
    model: ModelName = "fast"
    backend: BackendName = "auto"
    pause_on_end_change: bool = True

    @model_validator(mode="after")
    def _end_after_start(self) -> "RunConfig":
        if self.end_s is not None and self.end_s <= self.start_s:
            raise ValueError("end_s must be greater than start_s")
        return self


class IdentityClick(Model):
    t: NonNegative
    px: float
    py: float
    wrong_from: NonNegative | None = None  # "that was not me from here on": withdraw the rows

    @model_serializer(mode="wrap")
    def _omit_unset(self, handler: SerializerFunctionWrapHandler) -> dict:
        data = handler(self)
        if data.get("wrong_from") is None:
            data.pop("wrong_from", None)  # an ordinary click is just t, px, py
        return data


class Person(Model):
    box: tuple[float, float, float, float]
    keypoints: list[Keypoint] = Field(min_length=26, max_length=26)
    role: Role
    foot_px: Point | None
    court_xy: Point | None
    airborne: bool


class LiveStats(Model):
    processed_frames: int = Field(ge=0)
    total_frames: int = Field(ge=0)
    process_fps: NonNegative
    eta_s: NonNegative | None
    me_tracked_pct: Percent
    me_distance_m: NonNegative
    me_speed_mps: NonNegative | None
    decode_ms: NonNegative
    detect_ms: NonNegative
    pose_ms: NonNegative


class LiveFrame(Model):
    run_id: str
    seq: int = Field(ge=0)
    t: float
    people: list[Person]
    stats: LiveStats
    gap_reason: str | None
    needs_identity: bool = False


class RunState(Model):
    id: str
    video_id: str
    status: RunStatus
    config: RunConfig
    message: str | None
    error: str | None
    stats: LiveStats
    backend_used: str | None
    clothing_too_alike: bool = False
    ended_early_at_s: float | None = None


class TrackPoint(Model):
    t: float
    x: float
    y: float
    airborne: bool


class Gap(Model):
    start_s: float
    end_s: float
    reason: str


class RunResult(Model):
    run_id: str
    points: list[TrackPoint]
    gaps: list[Gap]
    distance_m: NonNegative
    tracked_pct: Percent
    heatmap: list[list[int]]
    ended_early_at_s: float | None = None
