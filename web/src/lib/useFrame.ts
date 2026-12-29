import { useEffect, useState } from "react";
import { api, messageOf } from "../api";

export interface Still {
  image: ImageBitmap;
  time: number;
}

/** The video frame nearest `t`, fetched after the scrubber settles. Null `t` waits. */
export function useFrame(videoId: string, t: number | null) {
  const [still, setStill] = useState<Still | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (t === null) return;
    const controller = new AbortController();
    setLoading(true);
    const timer = window.setTimeout(async () => {
      try {
        const { blob, time } = await api.frame(videoId, t, controller.signal);
        const image = await createImageBitmap(blob);
        if (controller.signal.aborted) return;
        setStill({ image, time });
        setError(null);
        setLoading(false);
      } catch (e) {
        if (controller.signal.aborted) return;
        setError(messageOf(e));
        setLoading(false);
      }
    }, 120);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [videoId, t]);

  return { still, error, loading };
}
