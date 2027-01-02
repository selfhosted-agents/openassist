/* THE OFF-TOOL NOTE: a call the guard refused because the tool is switched Off says so in the thread, names the switch and links the
 * plugin where it is changed. It is drawn from what the guard itself recorded for the call: a refused call carries the sentence the
 * loop told the model, `Denied by policy [plugin-tool-off]: ...` (`core/agent/dispatch.py`), and a call that was refused never ran, so
 * no plugin wrote that text. The names come from the wire name `mcp__<plugin>__<tool>` and are drawn as text.
 *
 * ONE MORE REFUSAL IS SAID HERE: a shell command that named one of the owner's folders (`Denied by policy [bash-no-folders]`, `core/tools/mcp.py`). The
 * shell's box holds none of them, so the model is told to use the plugin's tools; the owner, who saw only "Refused" and the model asking them to confirm,
 * is told the same in the product's words, once a turn. Any other refusal is not a note: its row says "Refused" in the steps block. */
import { Link } from "react-router-dom";

import type { CallOutcome, SpanFrame, TraceStep } from "../../contract/wire";
import { isRefusal } from "../../kernel/lib/calls";
import { Icon } from "../../kernel/ui/Icon";
import { Shown } from "../../kernel/ui/Shown";

const OFF = "Denied by policy [plugin-tool-off]";
const NO_FOLDERS = "Denied by policy [bash-no-folders]";

type Row = { kind?: string; tool?: string; outcome?: CallOutcome; says?: string };

/** The tools of this turn the guard refused for being Off, each once, in the order they were called. */
export function offTools(rows: readonly (SpanFrame | TraceStep)[] | undefined): { plugin: string; tool: string }[] {
  const seen = new Map<string, { plugin: string; tool: string }>();
  for (const row of (rows ?? []) as Row[]) {
    if (row.kind !== "tool_call" || !isRefusal(row) || !row.says?.startsWith(OFF) || !row.tool?.startsWith("mcp__")) continue;
    const [plugin, ...tool] = row.tool.slice(5).split("__");
    if (plugin && tool.length) seen.set(row.tool, { plugin, tool: tool.join("__") });
  }
  return [...seen.values()];
}

/** How the refusal of a whole-disk `find /` says it named no folder (`core.tools.mcp.WHOLE_DISK`). */
export const WHOLE_DISK = "a search of the whole disk";

/** The shell's refusals of this turn for the owner's folders. */
const shellRefusals = (rows: readonly (SpanFrame | TraceStep)[] | undefined): Row[] =>
  ((rows ?? []) as Row[]).filter((row) => row.kind === "tool_call" && isRefusal(row) && row.tool === "bash" && !!row.says?.startsWith(NO_FOLDERS));

/** Whether a shell command of this turn was refused for naming one of the owner's folders, or for searching the whole disk for them. */
export function shellMissedFolders(rows: readonly (SpanFrame | TraceStep)[] | undefined): boolean {
  return shellRefusals(rows).length > 0;
}

export function OffNote({ rows }: { rows: readonly (SpanFrame | TraceStep)[] | undefined }) {
  return (
    <>
      {shellMissedFolders(rows) ? (
        <div role="note" data-testid="shell-folders-note"
          className="mt-3 flex max-w-[62ch] items-start gap-3 rounded-m border border-dashed border-line-ctl px-3.5 py-3 text-body">
          <Icon name="lock" size={16} className="mt-0.5 text-stop" />
          <div className="min-w-0 text-fg">
            <b className="font-semibold">From OpenAssist, not the model.</b>{" "}
            {/* A whole-disk search named no folder: the note says what the command did. */}
            {shellRefusals(rows).every((row) => row.says?.includes(WHOLE_DISK)) ? "A shell command searched the whole disk" : "A shell command named one of your folders"}, and nothing
            ran: its commands run in a box that holds only its own workspace. Your folders are reached through the connector you gave them to, and a change
            there asks you first.
            <div className="mt-1.5">
              <Link to="/plugins" className="inline-flex min-h-8 items-center text-ui font-semibold text-brand no-underline hover:underline">Your connectors and their folders</Link>
            </div>
          </div>
        </div>
      ) : null}
      {offTools(rows).map(({ plugin, tool }) => (
        <div key={`${plugin}/${tool}`} role="note" data-testid="off-note"
          className="mt-3 flex max-w-[62ch] items-start gap-3 rounded-m border border-dashed border-line-ctl px-3.5 py-3 text-body">
          <Icon name="lock" size={16} className="mt-0.5 text-stop" />
          <div className="min-w-0 text-fg">
            <b className="font-semibold">Not done.</b>{" "}
            <span className="[overflow-wrap:anywhere]"><Shown text={plugin} />'s <span className="font-mono"><Shown text={tool} /></span> is set to Off,
              so it was not offered. Nothing ran.</span>
            <div className="mt-1.5">
              <Link to={`/plugins/${encodeURIComponent(plugin)}?tools#plugin-tools`}
                className="inline-flex min-h-8 items-center text-ui font-semibold text-brand no-underline hover:underline">Change in <Shown text={plugin} /></Link>
            </div>
          </div>
        </div>
      ))}
    </>
  );
}
