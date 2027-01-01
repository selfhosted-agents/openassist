/* A SYSTEM NOTICE, NOT THE MODEL'S WORDS: when a plugin's call failed because its credential was missing or refused, or because the folder it was asked for is not one it was given, the
 * console says so itself, under the answer, with the one tap that fixes it: "From OpenAssist, not the model. GitHub rejected its token. Replace token". The model is not asked to explain it:
 * it was seen asking the owner to "provide the credentials again" in chat, which tells a person to hand a secret to the agent and breaks the product's promise that a key lives in the Vault
 * and is lent only to its sandbox.
 *
 * THE PLATFORM SAYS IT: a failed call carries `notice` (`core/runs/notices.py`: kind, code, plugin, what, fix), built from the reason and the tool's name and never from the plugin's own text,
 * live on the span and again on the reopened step. A step from a server that does not send one is read as before: the failed step's status and the plugin's own error text are MATCHED here
 * against a short table and never drawn, and the notice is the console's words. Once per plugin and kind in a turn. A refused call (a switch Off, a card denied) is not this: `OffNote`
 * and the guard's own rows say those, except one: a write the gate refused because its folder is read-only (`folder_read_only`, a denied step) is drawn here, and when its notice
 * names the `folder` the owner may widen, the fix is a button, "Allow changes in <folder>", that widens exactly that folder on the owner's click through the Folders setting's own route
 * (`PUT /plugins/{name}/settings`, built from a fresh read, as `Files.tsx` does), so whatever gate that route holds holds here: the owner's password, asked on a sheet that
 * names the folder. The model has no say: the folder is the server's. After outside text (`folder_read_only_outside`) the same button is drawn with the server's `warning` above it.
 * The button is drawn only after a fresh read finds that folder still read-only, and success is said only when the route's answer has it read and write: "Done: <folder> is
 * read-write.", with "Try again", which sends the product's fixed sentence (`tryAgainText`, never the model's words) through the ordinary send, as a new message. It is offered
 * only while the chat is idle (`onTryAgain` is absent while a turn runs) and only once; a reload draws no notice for a folder widened since, so it is gone then too.
 */
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import type { Notice, CallOutcome, SpanFrame, TraceStep } from "../../contract/wire";
import type { Folder, PluginDetail } from "../plugins/types";
import { api } from "../../kernel/lib/api";
import { folderPayload } from "../../kernel/lib/folderRows";
import { Button } from "../../kernel/ui/kit";
import { declined, errorText, notSaved } from "../../kernel/ui/feedback";
import { Icon } from "../../kernel/ui/Icon";
import { Shown } from "../../kernel/ui/Shown";
import { titleOf } from "../../kernel/lib/pluginName";
import { isFailure, isRefusal, isWait } from "../../kernel/lib/calls";
import { isLoaded } from "../../kernel/lib/loadedCall";

type Row = { kind?: string; tool?: string; outcome?: CallOutcome; says?: string; reason?: string; notice?: Notice };

/** What a plugin's own error text says when its credential was refused. */
const CREDENTIAL = /\b401\b|bad credentials|unauthori[sz]ed|invalid (api[ -]?)?(key|token)|(token|key|credential)s? (has |have |is |are )?(expired|revoked|rejected|invalid)|authentication failed/i;
/** What a files plugin's own error text says when the path is not in a folder it was given. */
const OUTSIDE = /path outside allowed director|outside (of )?(the )?(allowed|permitted) (director|folder)|not in (any |the )?allowed director|access denied[^.]*director/i;

/** What the notice draws: the platform's own when the call carries one, else this table's words for what the text matched. */
export type Said = Pick<Notice, "kind" | "plugin" | "what" | "fix" | "folder" | "tried" | "warning">;

/** What "Try again" sends once the folder is widened: the product's words, fixed, naming the folder the server named. */
export const tryAgainText = (hostDir: string) => `The folder ${hostDir} is now writable. Try the write again.`;

function matched(kind: Said["kind"], plugin: string): Said {
  const name = titleOf(plugin);
  return kind === "credential"
    ? { kind, plugin, what: `${name} rejected its token when it was asked. Nothing was retried, and the token was never shown to the model.`, fix: { label: "Replace token", href: "/vault" } }
    : { kind, plugin, what: `${name} cannot reach that folder. It is not one it was given. Nothing was read or written.`, fix: { label: "Add folder", href: `/plugins/${encodeURIComponent(plugin)}?pick=folder#plugin-files` } };
}

/** The notices of a call the gate refused before any card, on a `denied` step: the only refused calls drawn here. */
const REFUSED_ON_A_FOLDER = new Set(["folder_read_only", "folder_read_only_outside", "folder_not_given"]);

/** A fix is a console path: anything else the server sent is not followed. */
const safe = (href: string): string => (href.startsWith("/") && !href.startsWith("//") ? href : "/plugins");

/** The notices of this turn: one per plugin and kind, in the order the calls happened. Only a call that was allowed to run and failed counts; a tool that is not an MCP plugin's names none. */
export function noticesOf(rows: readonly (SpanFrame | TraceStep)[] | undefined): Said[] {
  const seen = new Map<string, Said>();
  for (const row of (rows ?? []) as Row[]) {
    if (row.kind !== "tool_call" || isLoaded(row)) continue;
    /* A refused call draws nothing here but a write the gate refused on a folder (read-only, or not one given), whose notice the server built. */
    if ((isRefusal(row) || isWait(row)) && !REFUSED_ON_A_FOLDER.has(row.notice?.code ?? "")) continue;
    if (row.notice) {
      const { kind, plugin, what, fix, folder, tried, warning } = row.notice;
      seen.set(`${plugin}:${kind}:${folder?.path ?? ""}`, { kind, plugin, what, fix: { label: fix.label, href: safe(fix.href) },
        ...(folder ? { folder: { path: folder.path, host_dir: folder.host_dir }, ...(warning ? { warning } : {}) } : {}),
        ...(tried ? { tried: { tool: tried.tool, ...(tried.file ? { file: tried.file } : {}) } } : {}) });
      continue;
    }
    if (!row.tool?.startsWith("mcp__") || !isFailure(row)) continue;
    /* A FOLDER GIVEN UNDER ANOTHER NAME (`~/Downloads` for `/mnt/downloads`, `core/runs/notices.granted_at`): the server told the model the path; nothing to add. */
    if (row.reason === "folder_elsewhere") continue;
    const text = `${row.says ?? ""}\n${row.reason ?? ""}`;
    const plugin = row.tool.slice(5).split("__")[0];
    const kind = !plugin ? null : CREDENTIAL.test(text) ? "credential" : OUTSIDE.test(text) ? "folder" : null;
    if (kind && plugin && !seen.has(`${plugin}:${kind}`)) seen.set(`${plugin}:${kind}`, matched(kind, plugin));
  }
  return [...seen.values()];
}

/** The plugin's folder the notice names, read fresh: a button is drawn only while it is still that folder, read-only, and widenable. An old chat whose folder
 *  was taken back, widened or replaced at the same path since gets the link. */
const widenable = (held: Folder[], folder: NonNullable<Said["folder"]>) =>
  held.find((r) => r.path === folder.path && r.host_dir === folder.host_dir && r.mode === "ro" && r.ceiling === "rw");

/** Widen the one folder the server named: a fresh read of the plugin, then its whole list back with that folder at its ceiling. True only when the route's
 *  answer says the folder is now read and write: a save that left it read-only (a plugin raised to the high tier meanwhile) is not claimed. */
async function allowChanges(plugin: string, folder: NonNullable<Said["folder"]>): Promise<boolean> {
  const base = `/plugins/${encodeURIComponent(plugin)}`;
  const held = (await api<PluginDetail>(base)).files ?? [];
  if (!widenable(held, folder)) throw new Error(`${titleOf(plugin)} no longer holds ${folder.host_dir} read-only`);
  const saved = await api<{ files?: Folder[] }>(`${base}/settings`, { method: "PUT", body: { files: folderPayload(held, folder.path, folder.host_dir, "rw") } });
  return (saved.files ?? []).some((r) => r.path === folder.path && r.host_dir === folder.host_dir && r.mode === "rw");
}

function Allow({ plugin, folder, fix, warning, onTryAgain }: { plugin: string; folder: NonNullable<Said["folder"]>; fix: Said["fix"]; warning?: string;
  onTryAgain?: (text: string) => void }) {
  /* Null until the fresh read answers: nothing is drawn, so a click aimed at the link never lands on the button that replaces it. */
  const [offered, setOffered] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  /* ONCE: a pressed "Try again" is not offered again, even when the chat is idle again after the run it started. */
  const [retried, setRetried] = useState(false);
  const { path, host_dir: dir } = folder;
  useEffect(() => {
    let live = true;
    api<PluginDetail>(`/plugins/${encodeURIComponent(plugin)}`)
      .then((fresh) => { if (live) setOffered(Boolean(widenable(fresh.files ?? [], { path, host_dir: dir }))); })
      .catch(() => { if (live) setOffered(false); });
    return () => { live = false; };
  }, [plugin, path, dir]);
  if (done) {
    return (
      <span className="flex flex-col items-start gap-1">
        <span role="status" className="text-meta text-fg-dim"><Shown text={`Done: ${folder.host_dir} is read-write.`} /></span>
        {onTryAgain && !retried ? (
          <Button size="xs" onClick={() => { setRetried(true); onTryAgain(tryAgainText(folder.host_dir)); }}>Try again</Button>
        ) : null}
      </span>
    );
  }
  if (offered === null) return null;
  if (!offered) return <FixLink fix={{ label: "Open folders", href: fix.href }} />;
  const click = () => {
    if (busy) return;
    setBusy(true);
    setSaid(null);
    allowChanges(plugin, folder)
      .then((widened) => (widened ? setDone(true) : setSaid(`Still read-only: ${titleOf(plugin)} keeps ${folder.host_dir} read-only.`)))
      .catch((e: unknown) => setSaid(declined(e) ? notSaved(e) : `Not changed: ${errorText(e)}`))
      .finally(() => setBusy(false));
  };
  return (
    <span className="flex flex-col items-start gap-1">
      {warning ? <span data-testid="notice-warning" className="text-meta text-fg"><Shown text={warning} /></span> : null}
      <Button size="xs" primary busy={busy} busyLabel="Allowing…" onClick={click}><Shown text={`Allow changes in ${folder.host_dir}`} /></Button>
      {said ? <span role="alert" className="text-meta text-stop"><Shown text={said} /></span> : null}
    </span>
  );
}

/** What was tried, as marked values apart from the sentence: the model's arguments may be a page's words, so they are quoted, monospace and escaped. */
function Tried({ tried }: { tried: NonNullable<Said["tried"]> }) {
  const value = "rounded-sm bg-surface-3 px-1 font-mono text-meta [overflow-wrap:anywhere]";
  return (
    <span data-testid="notice-tried" className="mt-1 block text-meta text-fg-dim">
      Tried{tried.file ? <> <code className={value}>“<Shown text={tried.file} />”</code></> : null} with <code className={value}><Shown text={tried.tool} /></code>
    </span>
  );
}

function FixLink({ fix }: { fix: Said["fix"] }) {
  return <Link to={fix.href} className="inline-flex min-h-8 items-center text-ui font-semibold text-brand no-underline hover:underline max-nav:min-h-11"><Shown text={fix.label} /></Link>;
}

/** `onTryAgain` sends a message through the chat's ordinary send; the thread passes it only while the chat is idle. */
export function SystemNotices({ rows, onTryAgain }: { rows: readonly (SpanFrame | TraceStep)[] | undefined; onTryAgain?: (text: string) => void }) {
  return (
    <>
      {noticesOf(rows).map(({ kind, plugin, what, fix, folder, tried, warning }) => (
        <div key={`${plugin}:${kind}:${folder?.path ?? ""}`} role="note" data-testid="system-notice" data-kind={kind}
          className="mt-3 flex max-w-[62ch] items-start gap-3 rounded-m bg-stop-soft px-3.5 py-3 text-body">
          <Icon name={kind === "credential" ? "key" : "folder"} size={16} className="mt-0.5 shrink-0 text-stop" />
          <div className="min-w-0 flex-1 text-fg">
            <span className="block text-meta text-fg-dimmer">From OpenAssist, not the model</span>
            <span className="[overflow-wrap:anywhere]"><Shown text={what} /></span>
            {tried ? <Tried tried={tried} /> : null}
            <div className="mt-1.5">
              {folder ? <Allow plugin={plugin} folder={folder} fix={fix} warning={warning} onTryAgain={onTryAgain} /> : <FixLink fix={fix} />}
            </div>
          </div>
        </div>
      ))}
    </>
  );
}
