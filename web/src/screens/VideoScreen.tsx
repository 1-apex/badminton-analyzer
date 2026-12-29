import { useCallback, useEffect, useRef, useState, type DragEvent, type FormEvent } from "react";
import { api, messageOf } from "../api";
import { FrameCanvas } from "../components/FrameCanvas";
import { Notice } from "../components/Notice";
import { clock, codecName, duration } from "../lib/format";
import { useFrame } from "../lib/useFrame";
import type { RunState, VideoInfo } from "../types";

interface Props {
  selected: VideoInfo | null;
  onSelect: (video: VideoInfo) => void;
  onContinue: () => void;
  onOpenRun: (run: RunState) => void;
}

const STATUS_TEXT: Record<RunState["status"], string> = {
  loading_models: "Loading models",
  running: "Running",
  paused: "Paused",
  stopped: "Stopped",
  done: "Finished",
  failed: "Failed",
};

const noDraw = () => undefined;

function Preview({ video }: { video: VideoInfo }) {
  // A little way in: the very first frame of a recording is often the phone being set down.
  const { still, error, loading } = useFrame(video.id, Math.min(5, video.duration_s / 4));
  return (
    <FrameCanvas
      video={video}
      image={still?.image ?? null}
      label={`Preview frame of ${video.name}`}
      draw={noDraw}
      overlay={
        error ? (
          <Notice tone="error">{error}</Notice>
        ) : loading && !still ? (
          <Notice>Reading a preview frame...</Notice>
        ) : null
      }
    />
  );
}

export function VideoScreen({ selected, onSelect, onContinue, onOpenRun }: Props) {
  const [videos, setVideos] = useState<VideoInfo[] | null>(null);
  const [runs, setRuns] = useState<RunState[]>([]);
  const [path, setPath] = useState("");
  const [busy, setBusy] = useState(false);
  const [browsing, setBrowsing] = useState(false);
  const [progress, setProgress] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const refresh = useCallback(async () => {
    try {
      const [list, runList] = await Promise.all([api.videos(), api.runs()]);
      setVideos(
        list.sort((a, b) => Number(b.is_demo) - Number(a.is_demo) || a.name.localeCompare(b.name)),
      );
      setRuns(runList);
    } catch (e) {
      setError(messageOf(e));
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const first = videos?.[0];
  useEffect(() => {
    if (!selected && first) onSelect(first);
  }, [selected, first, onSelect]);

  async function add(action: () => Promise<VideoInfo | null>) {
    setBusy(true);
    setError(null);
    try {
      const video = await action();
      if (video) {
        onSelect(video);
        await refresh();
      }
      return true;
    } catch (e) {
      setError(messageOf(e));
      return false;
    } finally {
      setBusy(false);
      setProgress(null);
    }
  }

  async function browse() {
    setBrowsing(true);
    await add(api.browse);
    setBrowsing(false);
  }

  async function openPath(event: FormEvent) {
    event.preventDefault();
    // Windows "Copy as path" wraps the path in quotes.
    const clean = path.trim().replace(/^"(.*)"$/, "$1");
    if (clean && (await add(() => api.openPath(clean)))) setPath("");
  }

  function upload(file: File | undefined) {
    if (!file || busy) return;
    setProgress(0);
    void add(() => api.upload(file, setProgress));
  }

  function drop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    upload(event.dataTransfer.files[0]);
  }

  const nameOf = (id: string) => videos?.find((v) => v.id === id)?.name ?? "Video no longer available";

  return (
    <div
      className="screen videos"
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false);
      }}
      onDrop={drop}
    >
      <aside className="panel side">
        <div className="side-head">
          <button type="button" className="primary big" disabled={busy} onClick={() => void browse()}>
            Open a video
          </button>
          <p className="muted small">
            {browsing
              ? "Choose the file in the window that opened. Check the taskbar if you cannot see it."
              : "Opens the file where it is. Nothing is copied or uploaded."}
          </p>
          {error && <Notice tone="error">{error}</Notice>}
        </div>
        <div className="side-body">
          <h3>Videos</h3>
          {videos === null && !error && <p className="muted">Looking for videos...</p>}
          {videos?.length === 0 && <p className="muted">No videos yet. Open one to begin.</p>}
          <ul className="video-list">
            {videos?.map((video) => (
              <li key={video.id}>
                <button
                  type="button"
                  aria-pressed={selected?.id === video.id}
                  title={video.path}
                  onClick={() => onSelect(video)}
                >
                  <span className="video-name">
                    {video.name}
                    {video.is_demo && <span className="chip">Demo</span>}
                  </span>
                  <span className="muted num">{duration(video.duration_s)}</span>
                </button>
              </li>
            ))}
          </ul>

          <h3>Past runs</h3>
          {runs.length === 0 && <p className="muted">None yet.</p>}
          <ul className="run-list">
            {runs.map((run) => (
              <li key={run.id}>
                <span>
                  {nameOf(run.video_id)}
                  <span className="muted num">
                    {run.status === "done" && run.ended_early_at_s != null
                      ? `Ended early at ${clock(run.ended_early_at_s)}`
                      : STATUS_TEXT[run.status]}
                    , {run.stats.processed_frames} of {run.stats.total_frames} frames
                  </span>
                </span>
                <button type="button" onClick={() => onOpenRun(run)}>
                  {run.status === "done" ? "View result" : "Open"}
                </button>
              </li>
            ))}
          </ul>

          <h3>Other ways to add</h3>
          <form className="row tight" onSubmit={openPath}>
            <label className="grow">
              <span>Paste a file path (opened in place)</span>
              <input
                type="text"
                value={path}
                onChange={(e) => setPath(e.target.value)}
                placeholder="C:\Videos\match.mp4"
                spellCheck={false}
              />
            </label>
            <button type="submit" disabled={busy || !path.trim()}>
              Open
            </button>
          </form>
          <div className={dragging ? "drop dragging" : "drop"}>
            {progress === null ? (
              <>
                <p className="small muted">Or drop a file on this page. This makes a copy in data/raw.</p>
                <button type="button" disabled={busy} onClick={() => fileInput.current?.click()}>
                  Copy a file in
                </button>
                <input
                  ref={fileInput}
                  type="file"
                  hidden
                  accept="video/*,.mkv,.mts,.m2ts"
                  onChange={(e) => {
                    upload(e.target.files?.[0]);
                    e.target.value = "";
                  }}
                />
              </>
            ) : (
              <label>
                <span className="num">
                  {progress < 1 ? `Copying ${Math.round(progress * 100)}%` : "Checking the video..."}
                </span>
                <progress value={progress} max={1} />
              </label>
            )}
          </div>
        </div>
      </aside>

      <section className="panel media">
        {selected ? (
          <>
            <Preview key={selected.id} video={selected} />
            <div className="video-bar">
              <div>
                <h2 title={selected.path}>{selected.name}</h2>
                <dl className="facts num">
                  <div>
                    <dt>Length</dt>
                    <dd>{clock(selected.duration_s)}</dd>
                  </div>
                  <div>
                    <dt>Resolution</dt>
                    <dd>
                      {selected.width} x {selected.height}
                    </dd>
                  </div>
                  <div>
                    <dt>Frame rate</dt>
                    <dd>
                      {selected.avg_fps.toFixed(1)} fps{selected.is_vfr ? ", variable" : ""}
                    </dd>
                  </div>
                  <div>
                    <dt>Codec</dt>
                    <dd>{codecName(selected.codec)}</dd>
                  </div>
                </dl>
              </div>
              <button type="button" className="primary big" onClick={onContinue}>
                Mark the court
              </button>
            </div>
          </>
        ) : (
          <div className="empty">
            <h2>No video selected</h2>
            <p className="muted">Open a match video to see a preview here.</p>
          </div>
        )}
      </section>
    </div>
  );
}
