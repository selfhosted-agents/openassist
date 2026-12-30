/* The Data section's retention rows. LOG RETENTION (`retention.logs_days`) is the prototype's: a select of 30 days, 90 days or 1 year for how long runs and their traces are kept, the
 * nightly prune deleting what is older. It covers runs and traces and NEVER the audit chain, which is the sentinel's own record, kept for ever, and the row says so.
 *
 * KEEP PROMPT AND RESPONSE TEXT (`retention.days`) is the owner's own, kept as a quieter row after it: whether the words of a model call are kept, and for how many
 * days (`GET`/`PUT /settings`). Off is the default: the trace keeps sizes and
 * token counts and not the words. The day counts on offer are the policy's, sent as the row's
 * `choices`; a stored value above the policy ceiling is shown as the ceiling and the row says so
 * (`inert`), as the background-task slots lever does. */
import { useState } from "react";

import { say } from "../../kernel/lib/said";
import { Seg } from "../../kernel/ui/kit";
import { Said, errorText } from "../../kernel/ui/feedback";

import { Item, type Save, type Setting } from "./parts";

const label = (days: number): string => (days ? `${days} days` : "off");

export function RetentionRow({ row, save }: { row: Setting; save: Save }) {
  const [said, setSaid] = useState<string | null>(null);
  const days = row.choices.map(Number).filter((n) => n > 0);
  const options = [0, ...days].map((n) => ({ key: String(n), label: label(n) }));
  const stored = Number(row.value) || 0;
  /* What is actually kept: a value above the ceiling is kept as the ceiling. */
  const kept = days.length && stored > Math.max(...days) ? Math.max(...days) : stored;
  return (
    <Item id="set-keep-text" data-spec="settings.retention" title="Keep the full text of each run in Activity" desc={row.help}
      below={<Said text={said ?? row.inert ?? null} bad={!!said} />}>
      <Seg label="Keep the full text of each run in Activity" options={options} value={String(kept)}
        onChange={(key) => {
          setSaid(null);
          save(row.key, Number(key)).then(() => say(Number(key) ? `Keeping the full text of each run for ${label(Number(key))}.` : "Not keeping the full text of each run."))
            .catch((e: unknown) => setSaid(errorText(e)));
        }} />
    </Item>
  );
}

const LOG_NAMES: Record<string, string> = { "30": "30 days", "90": "90 days", "365": "1 year" };

/** The prototype's Log retention row: a select, the audit chain named as outside it. */
export function LogRetentionRow({ row, save }: { row: Setting; save: Save }) {
  const [said, setSaid] = useState<string | null>(null);
  const options = row.choices.map((c) => ({ value: c, label: LOG_NAMES[c] ?? `${c} days` }));
  const stored = String(Number(row.value) || row.choices[1] || "");
  return (
    <Item id="set-log-retention" title="Log retention" desc="Runs and their traces. Older ones are deleted each night. What they cost stays in Usage's total; By task no longer counts them. The audit chain is kept for ever."
      below={<Said text={said} bad />}>
      <label className="sr-only" htmlFor="log-retention">Log retention</label>
      <select id="log-retention" className="input min-h-11 w-auto sm:min-h-0" value={stored}
        onChange={(e) => {
          setSaid(null);
          const picked = e.target.value;
          save(row.key, Number(picked)).then(() => say(`Log retention set to ${LOG_NAMES[picked] ?? `${picked} days`}.`))
            .catch((err: unknown) => setSaid(errorText(err)));
        }}>
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </Item>
  );
}
