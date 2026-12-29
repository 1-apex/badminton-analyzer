import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { VideoInfo } from "../types";
import { Correction } from "./Correction";
import { ConfirmRemoval, MarkStatus } from "./RemovalNotes";

const video = {
  id: "v", name: "v.mp4", path: "v.mp4", width: 1280, height: 720, duration_s: 40,
  codec: "h264", avg_fps: 30, is_vfr: false, rotation: 0, is_demo: false,
} satisfies VideoInfo;

const control = (initial: [number, number] | null) =>
  renderToStaticMarkup(
    <Correction
      video={video} start={0} end={40} initial={initial} busy={false} points={[]}
      homography={null} interval={0.1} onApply={() => undefined} onCancel={() => undefined}
    />,
  );
const removeButton = (html: string) => html.match(/<button[^>]*>Remove this stretch<\/button>/)?.[0];

describe("Correction", () => {
  it("starts with no stretch chosen and the removal disabled", () => {
    const html = control(null);
    expect(removeButton(html)).toContain('disabled=""');
    expect(html.match(/<input type="checkbox"[^>]*>/)?.[0]).not.toContain("checked");
    expect(html).toContain("Set where the stretch starts and ends.");
    expect(html.match(/not set/g)).toHaveLength(2);
  });
  it("is ready when a stretch was picked on the timeline", () => {
    const button = removeButton(control([3, 6]));
    expect(button).not.toContain("disabled");
    expect(button).toContain('class="danger"');
  });
});

describe("ConfirmRemoval", () => {
  it("says how much will be removed", () => {
    const html = renderToStaticMarkup(
      <ConfirmRemoval
        removal={{ removedS: 25, trackedS: 30, confirm: true }} busy={false}
        onConfirm={() => undefined} onKeep={() => undefined}
      />,
    );
    expect(html).toContain("removes 25.0 s of the 30.0 s you were tracked (83%)");
    expect(html).toContain("Keep it");
  });
});

describe("MarkStatus", () => {
  it("says when there is no saved position", () => {
    expect(renderToStaticMarkup(<MarkStatus tracked={false} />)).toContain("Not tracked here");
    expect(renderToStaticMarkup(<MarkStatus tracked />)).not.toContain("Not tracked here");
  });
});
