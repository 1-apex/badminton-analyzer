import type { ReactNode } from "react";

export function Notice({ tone = "info", children }: { tone?: "info" | "warn" | "error"; children: ReactNode }) {
  return (
    <p className={`notice notice-${tone}`} role={tone === "error" ? "alert" : "status"}>
      {tone !== "info" && <strong>{tone === "error" ? "Problem: " : "Check: "}</strong>}
      {children}
    </p>
  );
}

export const CLOTHING_TOO_ALIKE =
  "You and your opponent are dressed too alike to tell apart. If you change ends, click yourself " +
  "again, or the app may follow the wrong player.";

export const DISTANCE_LOW =
  "Probably reads low: time when you were not tracked is not counted, and quick turns are smoothed.";

/** The live panel is narrow, so both caveats share one short paragraph. */
export const LIVE_CAVEAT =
  "Provisional: accuracy on this footage is not measured. Distance probably reads low: untracked " +
  "time is not counted and quick turns are smoothed.";

export const PROVISIONAL =
  "These numbers are provisional. Position accuracy on this footage has not been measured yet.";
