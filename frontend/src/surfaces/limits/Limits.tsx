/* `/limits`, a page of Settings: how long, how far and how much the assistant may run, each in plain words ("Longest command it may run: 10 min") with the range it
 * may sit in and where its value comes from. READ ONLY: `GET /policy` serves every `limit` row of `core/settings/surface.py`, grouped, with the label and the words,
 * and a limit is moved in the file the row names. A hard line shows its lock.
 * A row with `running` is a CEILING: another service's environment picks the value in force under it, and the console cannot read that environment, so the
 * row shows the built-in default with the ceiling and says where the running value is set. It never claims a value it cannot see. */
import { api } from "../../kernel/lib/api";
import { answered, useResource } from "../../kernel/lib/useResource";
import type { PolicyBound } from "../../contract/wire";
import { Icon } from "../../kernel/ui/Icon";
import { Page } from "../../kernel/ui/kit";
import { Failed, Skeleton } from "../../kernel/ui/State";
import { Tag } from "../../kernel/ui/Tag";

/** The file the page tells the owner to edit; a row held elsewhere names its own file. */
export const POLICY_FILE = "config/policy.json";

/** A limit that cannot move: a hard line, or a range with one value in it. */
export const locked = (b: PolicyBound): boolean => b.floor || (b.range !== null && b.range[0] === b.range[1]);

/** Where a value comes from, in words. */
export function sourceWords(b: PolicyBound): string {
  const where = b.source === "you" ? "set by you" : `in ${b.file || POLICY_FILE}`;
  if (b.running && b.source === "environment") return `Set in the ${b.running.service}'s environment (default ${b.running.display}).`;
  if (b.running) return `Ceiling ${b.display}, ${where}; the running value is set in the ${b.running.service}'s environment (default ${b.running.display}).`;
  return b.source === "you" ? "Set by you" : `Set in ${b.file || POLICY_FILE}`;
}

/** The rows in their groups, in the order the server sends them. */
export function grouped(bounds: PolicyBound[]): [string, PolicyBound[]][] {
  const out = new Map<string, PolicyBound[]>();
  for (const b of bounds) out.set(b.group, [...(out.get(b.group) ?? []), b]);
  return [...out];
}

function Row({ b }: { b: PolicyBound }) {
  const fixed = locked(b);
  return (
    <li className="flex items-center gap-3 border-t border-line px-4 py-3 first:border-t-0">
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2 text-ui font-medium text-fg">
          {b.label}
          {fixed ? <Tag><Icon name="lock" size={12} /> Locked</Tag> : null}
        </div>
        {b.range_display && !fixed ? <div className="text-body text-fg-dim">From {b.range_display.low} to {b.range_display.high}</div> : null}
        {b.note ? <div className="text-body text-fg-dimmer">{b.note}</div> : null}
        <div className="text-body text-fg-dimmer">{sourceWords(b)}</div>
      </div>
      <span className="shrink-0 text-right">
        <span className="block font-mono text-body tnum text-fg">{b.running ? b.running.display : b.display}</span>
        {b.running ? <span className="block text-body text-fg-dimmer">default</span> : null}
      </span>
    </li>
  );
}

export default function Limits() {
  const bounds = useResource<{ bounds: PolicyBound[] }>(() => api<{ bounds: PolicyBound[] }>("/policy"), []);
  const got = answered(bounds)?.bounds;
  return (
    <Page title="Limits" subtitle="How long, how far and how much it may run.">
      <p className="m-0 mb-4 text-body text-fg-dim">
        To change a limit, edit the file its row names (most are in <code className="font-mono">{POLICY_FILE}</code>) in the OpenAssist folder and restart
        OpenAssist. A running value set in a service&apos;s environment changes in that service&apos;s environment file.
      </p>
      {bounds.data === null && bounds.error === null ? <Skeleton lines={4} shape="card" /> : null}
      {bounds.error ? <Failed error={bounds.error} retry={bounds.reload} read="the limits" /> : null}
      {got ? (
        <>
          {grouped(got).map(([group, rows]) => (
            <section key={group} className="mb-5">
              <h2 className="m-0 mb-2 text-title font-semibold text-fg">{group}</h2>
              <ul className="m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest" aria-label={group}>
                {rows.map((b) => <Row key={b.key} b={b} />)}
              </ul>
            </section>
          ))}
          <p className="mt-3 text-body italic text-fg-dimmer">A task that is running keeps the limits it started with.</p>
        </>
      ) : null}
    </Page>
  );
}
