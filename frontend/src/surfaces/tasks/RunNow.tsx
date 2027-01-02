/* Run now: the press that starts a task without waiting for its clock, and what it says while the run goes and once it is over. One button beside the title of a task's page.
 * While a run is going it is busy and starts nothing more; a bar under the head says so, and a line read aloud (`aria-live`) says when it finished or failed. The bar has no
 * figure while the run goes because the scheduler reports none: it is an indeterminate progressbar, and full once the run is over. */
import { Icon } from "../../kernel/ui/Icon";
import { Button } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";

/** Said where a task that is off is asked to run: the sentinel mints a task no capability while it is off, so the run could only fail. */
export const OFF_WORDS = "It is off, so it will not run. Switch it on first.";

export type Phase = "idle" | "running" | "done";

export function RunNow({ phase, onPress, off = false }: { phase: Phase; onPress: () => void; off?: boolean }) {
  return (
    <Button primary busy={phase === "running"} onClick={onPress} disabled={off} title={off ? OFF_WORDS : undefined}
      busyLabel={<span className="inline-flex items-center gap-1.5"><Icon name="play" size={14} />Running…</span>}>
      <span className="inline-flex items-center gap-1.5"><Icon name={phase === "done" ? "check" : "play"} size={14} />{phase === "done" ? "Run again" : "Run now"}</span>
    </Button>
  );
}

/** The bar and the line under the head: nothing before a run, a pulse while it goes, a full quiet bar and what it came to after. The line is in the page from the start (out of
 *  sight until there is something to say) so that what it says is read aloud; `bad` turns a failed run's red, and its words say it failed too. */
export function RunProgress({ phase, line, bad = false }: { phase: Phase; line: string; bad?: boolean }) {
  return (
    <div className={phase === "idle" ? "sr-only" : "-mb-2"}>
      {phase === "idle" ? null : (
        <div role="progressbar" aria-label="Run progress" aria-valuemin={0} aria-valuemax={100} {...(phase === "done" ? { "aria-valuenow": 100 } : {})}
          className="h-[3px] overflow-hidden rounded-[3px] bg-surface-3">
          <div className={`h-full ${phase === "done" ? `w-full ${bad ? "bg-stop" : "bg-fg-dimmer"}` : "working-pulse w-1/3 bg-brand"}`} />
        </div>
      )}
      <div aria-live="polite" className={`mt-1.5 flex items-center gap-1.5 text-meta ${bad ? "text-stop" : "text-fg-dim"}`}>
        {phase === "idle" ? null : phase === "running" ? "Running" : <><Icon name={bad ? "alert" : "check"} size={13} /><Shown text={line} /></>}
      </div>
    </div>
  );
}
