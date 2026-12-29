import type { Removal } from "../lib/correction";
import { Notice } from "./Notice";

/** Said over the frame, so the owner knows what they are judging. */
export function MarkStatus({ tracked }: { tracked: boolean }) {
  return tracked ? (
    <Notice>Yellow "You" marks where the app had you.</Notice>
  ) : (
    <Notice tone="warn">Not tracked here</Notice>
  );
}

interface Props {
  removal: Removal;
  busy: boolean;
  onConfirm: () => void;
  onKeep: () => void;
}

/** Second step for a removal that takes most of what was tracked. */
export function ConfirmRemoval({ removal, busy, onConfirm, onKeep }: Props) {
  const percent = Math.round((100 * removal.removedS) / removal.trackedS);
  return (
    <div className="confirm-removal" role="alertdialog" aria-label="Confirm removal">
      <strong>
        This removes {removal.removedS.toFixed(1)} s of the {removal.trackedS.toFixed(1)} s you were
        tracked ({percent}%), for good.
      </strong>
      <div className="row tight">
        <button type="button" className="danger" disabled={busy} onClick={onConfirm}>
          Yes, remove it
        </button>
        <button type="button" onClick={onKeep}>
          Keep it
        </button>
      </div>
    </div>
  );
}
