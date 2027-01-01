/* WHAT THE CONVERSATION DRAWS OF A TURN THAT DID NOT END ON ITS OWN, AND WHAT IT LEAVES OUT.
 *
 * A turn that reached its step limit (`core/runs/capped.py`) did not stop mid-work: it said what is done and what is left, and the line under its answer offers Continue,
 * which is the owner's own next message and starts the step count again. Offered on the newest answer only, and only while nothing runs.
 *
 * A helper's rows (`kind: "subagent"`: its report, or the bubble of a card it waits on) are not conversation: the helper is a line under the answer that started
 * it (`Helpers.tsx`), its card is in the sheet (`ApprovalSheet.tsx`), and the parent answers once. A follow-up turn's question (`kind: "followup"`) is the system's
 * line, and is drawn as one (`FollowUpLine`), never as a bubble in the owner's name. A parent that answers again because a report arrived as it finished puts the
 * new answer in the old one's place, and says so under it (`UpdatedLine`).
 */
import type { Message } from "../../kernel/lib/turntypes";

/** `messages.kind` of a follow-up turn's question (`core/subagents/followup.py`'s `FOLLOWUP`). */
export const FOLLOWUP = "followup";

/** What Continue sends, as the owner's message. */
export const CONTINUE_TEXT = "Continue from where you stopped.";

/** Whether a stored row is drawn in the conversation: a helper's rows are not. */
export function inThread(message: Message): boolean {
  return message.kind !== "subagent";
}

/** A follow-up turn's question, drawn as the system's line it is: never a bubble in the owner's name. */
export function FollowUpLine() {
  return (
    <p role="note" data-testid="followup-line"
      className="m-0 my-3 flex items-center gap-3 text-meta text-fg-dimmer before:h-px before:flex-1 before:bg-line after:h-px after:flex-1 after:bg-line">
      <span>Background tasks finished: answering</span>
    </p>
  );
}

/** Under an answer the run wrote again once its background tasks reported back (`Turn.updated`): the words above replaced the ones that were there. */
export function UpdatedLine() {
  return <p data-testid="updated-line" role="note" className="m-0 mt-2 text-meta text-fg-dimmer">Updated with task results</p>;
}

export function ContinueLine({ limit, onContinue }: { limit: number; onContinue?: () => void }) {
  return (
    <p data-testid="continue-line" className="m-0 mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-meta text-fg-dimmer">
      <span>Paused at its step limit{limit ? ` (${limit} tool calls)` : ""}.</span>
      {onContinue ? (
        <button type="button" data-testid="continue" onClick={onContinue}
          className="inline-flex h-8 cursor-pointer items-center rounded-in border border-line-hi bg-surface px-3 text-ui font-[550] text-fg hover:bg-surface-2 max-nav:h-11 pointer-coarse:h-11">
          Continue
        </button>
      ) : null}
    </p>
  );
}
