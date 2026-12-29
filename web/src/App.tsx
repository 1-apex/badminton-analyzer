import { useCallback, useEffect, useState } from "react";
import { api, messageOf } from "./api";
import { Notice } from "./components/Notice";
import { CourtScreen } from "./screens/CourtScreen";
import { LiveScreen } from "./screens/LiveScreen";
import { ResultScreen } from "./screens/ResultScreen";
import { VideoScreen } from "./screens/VideoScreen";
import { YouScreen } from "./screens/YouScreen";
import type { RunState, SavedCalibration, VideoInfo } from "./types";

type Step = "video" | "court" | "you" | "live" | "result";

const STEPS: [Step, string][] = [
  ["video", "Video"],
  ["court", "Court"],
  ["you", "You"],
  ["live", "Live"],
  ["result", "Result"],
];

const ACTIVE = new Set<RunState["status"]>(["loading_models", "running", "paused"]);

export function App() {
  const [step, setStep] = useState<Step>("video");
  const [video, setVideo] = useState<VideoInfo | null>(null);
  const [calibration, setCalibration] = useState<SavedCalibration | null>(null);
  const [run, setRun] = useState<{ id: string; status: RunState["status"] | null } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const selectVideo = useCallback(
    (next: VideoInfo) => {
      if (next.id === video?.id) return;
      setVideo(next);
      setCalibration(null);
      setRun(null);
      api
        .calibration(next.id)
        .then(setCalibration)
        .catch((e) => setError(messageOf(e)));
    },
    [video?.id],
  );

  const openRun = useCallback(async (state: RunState, target?: Step) => {
    setError(null);
    try {
      const found = (await api.videos()).find((v) => v.id === state.video_id);
      if (!found) {
        setError("The video for this run is no longer there. Open it again by its path.");
        return;
      }
      setVideo(found);
      setCalibration(await api.calibration(found.id));
      setRun({ id: state.id, status: state.status });
      setStep(target ?? (state.status === "done" ? "result" : "live"));
    } catch (e) {
      setError(messageOf(e));
    }
  }, []);

  // Reopening the browser during a run goes straight back to it.
  useEffect(() => {
    api
      .runs()
      .then((runs) => {
        const active = runs.find((r) => ACTIVE.has(r.status));
        if (active) void openRun(active, "live");
      })
      .catch((e) => setError(messageOf(e)));
  }, [openRun]);

  const onRunState = useCallback(
    (state: RunState) => setRun({ id: state.id, status: state.status }),
    [],
  );

  const available: Record<Step, boolean> = {
    video: true,
    court: video !== null,
    you: video !== null && calibration?.confirmed === true,
    live: run !== null && video !== null,
    result: run !== null && (run.status === "done" || run.status === "stopped"),
  };

  return (
    <>
      <header className="topbar">
        <h1>Movement analyzer</h1>
        <nav aria-label="Steps">
          <ol className="stepper">
            {STEPS.map(([id, label], i) => (
              <li key={id}>
                <button
                  type="button"
                  aria-current={step === id ? "step" : undefined}
                  disabled={!available[id]}
                  onClick={() => setStep(id)}
                >
                  <span className="num">{i + 1}</span> {label}
                </button>
              </li>
            ))}
          </ol>
        </nav>
        <span className="context muted">{video?.name}</span>
      </header>
      <main>
        {error && (
          <div className="toast">
            <Notice tone="error">{error}</Notice>
            <button type="button" onClick={() => setError(null)}>
              Dismiss
            </button>
          </div>
        )}
        {step === "video" && (
          <VideoScreen
            selected={video}
            onSelect={selectVideo}
            onContinue={() => setStep("court")}
            onOpenRun={(state) => void openRun(state)}
          />
        )}
        {step === "court" && video && (
          <CourtScreen
            key={video.id}
            video={video}
            calibration={calibration}
            onCalibration={setCalibration}
            onContinue={() => setStep("you")}
          />
        )}
        {step === "you" && video && calibration?.confirmed && (
          <YouScreen
            key={video.id}
            video={video}
            calibration={calibration}
            onStarted={(id) => {
              setRun({ id, status: null });
              setStep("live");
            }}
          />
        )}
        {step === "live" && video && run && (
          <LiveScreen
            key={run.id}
            runId={run.id}
            video={video}
            calibration={calibration}
            onState={onRunState}
            onResult={() => setStep("result")}
          />
        )}
        {step === "result" && run && video && (
          <ResultScreen key={run.id} runId={run.id} video={video} onBack={() => setStep("live")} />
        )}
      </main>
    </>
  );
}
