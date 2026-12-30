/* What a plugin's page leads with: the one thing it needs from you. A plugin that reads folders leads with Folders (`FolderRows`, opened on the picker when the
 * address says `?pick=folder`, where Install sends a plugin that has none yet), one that signs in leads with Account; under it, one line says where its tools
 * stand ("10 reads allowed, 4 changes ask first · Change"), and the full list of tools is folded behind Change. Above all of it, while the plugin's image is
 * being made ready again (`image`), a line says so, and one that could not be says what to do with a Try again. */
import { useEffect, useState, type ReactNode } from "react";
import { useSearchParams } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { Button } from "../../kernel/ui/kit";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Shown } from "../../kernel/ui/Shown";
import { FolderRows } from "./Files";
import { Side } from "./Side";
import { ToolsSection } from "./Tools";
import type { ImageState, PluginDetail, Secret, Tool } from "./types";
import { KEY_REFUSED } from "../../kernel/lib/keyRefused";
import { FILES_ID, cap } from "./words";

/** How often a page whose image is being prepared reads the plugin again. */
const PREPARE_POLL_MS = 3000;

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** Where the tools stand, in one line: "10 reads allowed, 4 changes ask first", with what else is allowed, asks or is off. */
export function toolsLine(tools: Tool[]): string {
  const read = (t: Tool) => t.direction === "read";
  const count = (keep: (t: Tool) => boolean) => tools.filter(keep).length;
  const parts = [
    [count((t) => read(t) && t.posture === "allow"), "read allowed", "reads allowed"],
    [count((t) => !read(t) && t.posture === "allow"), "change allowed", "changes allowed"],
    [count((t) => read(t) && t.posture === "ask"), "read asks first", "reads ask first"],
    [count((t) => !read(t) && t.posture === "ask"), "change asks first", "changes ask first"],
    [count((t) => t.posture === "off"), "tool off", "tools off"],
  ] as const;
  const said = parts.filter(([n]) => n > 0).map(([n, one, many]) => plural(n, one, many));
  return said.length ? said.join(", ") : "No tools";
}

/** The plugin's tools as one line with Change, which unfolds the whole list and its switches. */
export function ToolsLine({ plugin, reload }: { plugin: PluginDetail; reload: () => void }) {
  /* OPEN LIVES IN THE ADDRESS (`?tools`), so a reload or a link keeps the list open; replaced, not pushed, as a fold is no page. */
  const [params, setParams] = useSearchParams();
  const open = params.has("tools");
  const setOpen = (to: boolean) => setParams((now) => { const next = new URLSearchParams(now); if (to) next.set("tools", ""); else next.delete("tools"); return next; }, { replace: true });
  return (
    <section aria-label="Tools" className="card card-pad flex flex-col gap-3">
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <h2 className="m-0 text-title font-semibold">Tools</h2>
        <span data-testid="tools-line" className="text-body text-fg-dim">{toolsLine(plugin.tools)}</span>
        <span aria-hidden="true" className="text-fg-dimmer">·</span>
        <button type="button" aria-expanded={open} aria-controls="plugin-tools" onClick={() => setOpen(!open)}
          className="cursor-pointer border-0 bg-transparent p-0 text-body font-medium text-brand hover:underline max-nav:min-h-11">{open ? "Done" : "Change"}</button>
      </div>
      {open ? <div id="plugin-tools"><ToolsSection plugin={plugin} reload={reload} /></div> : null}
    </section>
  );
}

/** The first card of the page: Folders for a plugin that reads them, Account for one that signs in; none for a plugin that needs neither. */
/** A secret in words, never its id: "Google account" for a sign-in, "<plugin> key" for a plugin's one key, the id's words otherwise ("ha-token" is "Ha token"). */
export function secretWord(s: Secret, plugin: Pick<PluginDetail, "title" | "secrets">): string {
  if (s.kind === "oauth") return `${cap(s.name.split(/[-_]/)[0] ?? s.name)} account`;
  return (plugin.secrets ?? []).filter((k) => k.kind === "token").length === 1 ? `${plugin.title} key` : cap(s.name.replace(/[-_]+/g, " "));
}

export function Lead({ plugin, pick }: { plugin: PluginDetail; pick: boolean }) {
  if (plugin.files?.length) {
    return (
      <Side title="Folders" id={FILES_ID}>
        <FolderRows plugin={plugin} pick={pick} />
      </Side>
    );
  }
  const secrets = plugin.secrets ?? [];
  if (!secrets.length) return null;
  return (
    <Side title="Account">
      <ul aria-label="account" className="m-0 flex list-none flex-col gap-1 p-0 text-body">
        {secrets.map((s) => (
          <li key={s.name} className="flex flex-wrap items-baseline gap-2">
            <span className="text-fg-dim" title={s.name}><Shown text={secretWord(s, plugin)} /></span>
            {/* A HELD KEY ITS SERVICE REFUSED is not "saved": the plugin's latest call came back 401 or 403 (`key_refused`, the banner above says when). */}
            {/* AN OPTIONAL KEY NOBODY ADDED is no fault: the plugin starts without it (K6). */}
            <span className={!s.held ? (s.optional ? "text-fg-dim" : "text-signal") : plugin.key_refused ? "text-stop" : "text-fg"}>
              {s.held && plugin.key_refused ? (s.kind === "oauth" ? KEY_REFUSED.signInTag : KEY_REFUSED.tag)
                : s.kind === "oauth" ? (s.held ? "Signed in" : "Not signed in") : (s.held ? "Key saved" : s.optional ? "Not added (optional)" : "Key missing")}
            </span>
          </li>
        ))}
      </ul>
    </Side>
  );
}

/** The image line: `preparing`, read again until it is ready; `failed`, with the plain sentence and Try again. */
export function ImageLine({ name, image, reload }: { name: string; image: ImageState | undefined; reload: () => void }) {
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  useEffect(() => {
    if (image?.state !== "preparing") return;
    const timer = setTimeout(reload, PREPARE_POLL_MS);
    return () => clearTimeout(timer);
  }, [image, reload]);
  if (!image) return null;
  const again = () => {
    setBusy(true);
    setSaid(null);
    api<{ image: ImageState | null }>(`/plugins/${encodeURIComponent(name)}/prepare`, { method: "POST" })
      .then(reload)
      .catch((e: unknown) => setSaid(`Not started: ${errorText(e)}`))
      .finally(() => setBusy(false));
  };
  const body: ReactNode = image.state === "preparing"
    ? <p className="m-0 text-ui text-fg">Preparing: getting this connector ready on this computer again. It can be used once this is done.</p>
    : <p className="m-0 text-ui text-fg">{image.says ?? "It could not be made ready again."}</p>;
  return (
    <div role="status" data-testid="plugin-image" className="flex flex-wrap items-center gap-3 rounded-m bg-signal-soft px-4 py-3">
      <div className="min-w-0 flex-1">{body}<Said text={said} bad /></div>
      {image.state === "failed" ? <Button size="xs" busy={busy} busyLabel="Starting…" onClick={again}>Try again</Button> : null}
    </div>
  );
}
