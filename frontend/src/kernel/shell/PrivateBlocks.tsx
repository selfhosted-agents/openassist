/* A PRIVATE-DATA CARD'S FROM, TO AND WHAT LEAVES (docs/specs/park-resume.md, "The private-data card"; the prototype's `leakCard`).
 *
 * The three blocks are the guard's reading of the call, bound to it by the preview tag (`approval_card.shown_private`): where the private
 * data came from, where the call goes, and a line per thing that leaves, each by its class and its last digits and never the value.
 * The card still shows the exact action under them (invariant 4); this is the part a reader takes in first. Every value is drawn as text
 * (`Shown`): the label of a page the model read is the page's to choose.
 *
 * On a phone the two ends stack and the arrow turns to point down, as the prototype's `.flow` does at 390.
 */
import type { PrivateBlock } from "../../contract/wire";
import { Icon } from "../ui/Icon";
import { Fold } from "../ui/kit";
import { Shown } from "../ui/Shown";
import { titleOf, type Named } from "../lib/pluginName";
import { GAP_WORDS, READ_PROMISE, isGapMatch, isReadMatch } from "./words";

/** The most From labels drawn before the rest sit behind a fold; a session can read a dozen things. */
const FROM_SHOWN = 3;
/** Said for a card that names nothing it read: a number the model was given or wrote itself. */
export const FROM_NOTHING = "Nothing it read this turn";
export const FROM_NOTES = "Your notes";

/** Each label once, and a bare one not at all where a more particular one of the same lead is there: "Your notes" beside "Your notes · memory/people/a.md" says one thing twice. */
export const lessRepeated = (labels: readonly string[]): string[] =>
  labels.filter((label, i) => labels.indexOf(label) === i && !labels.some((other) => other.startsWith(`${label} · `)));

/** A plugin by the title its page gives it, and by its maker's spelling where the list has no row for it (`GitHub`, not `Github`). */
const named = (slug: string, plugins: readonly Named[]) => plugins.find((p) => p.name === slug)?.title || titleOf(slug);

/** A label of what was read, in the owner's words: `mcp__grafana__query` is "Grafana · query", a bare `mcp__grafana` is "Grafana", a page is
 *  "Page · <address>", a note is "Your notes · <path>"; anything else is drawn as the guard wrote it. */
export function sourceWords(label: string, plugins: readonly Named[] = []): string {
  const plugin = /^mcp__([^_].*?)(?:__(.+))?$/.exec(label);
  if (plugin) return plugin[2] ? `${named(plugin[1]!, plugins)} · ${plugin[2]}` : named(plugin[1]!, plugins);
  const [tool, ...rest] = label.split(" ");
  const what = rest.join(" ");
  const names: Record<string, string> = { web_fetch: "Page", WebFetch: "Page", web_search: "Search", WebSearch: "Search",
    memory_read: "Your notes", memory_search: "Your notes", connector_api: "Account", bash: "Shell", Bash: "Shell", recall_output: "Earlier output" };
  const name = names[tool ?? ""];
  return name ? (what ? `${name} · ${what}` : name) : label;
}

/** Where a read's words came from, as the card names it: a plugin by its title, the notes, a connector and a shell by what they are. */
export function readFromWords(source: string, plugins: readonly Named[] = []): string {
  const kinds: Record<string, string> = { memory: "Your notes", connector: "Your mail or calendar", shell: "A shell command" };
  return kinds[source] ?? named(source, plugins);
}

/** The plugin's title and the tool the card's call is made with, for the To end: `GitHub · create_issue`. */
function toWords(tool: string | null | undefined, plugin: string | null | undefined, plugins: readonly { name: string; title?: string | null }[]): string {
  if (!tool) return "";
  if (!plugin) return tool;
  const prefix = `mcp__${plugin}__`;
  const bare = tool.startsWith(prefix) ? tool.slice(prefix.length) : tool;
  return `${named(plugin, plugins)} · ${bare}`;
}

export function PrivateBlocks({ block, tool, plugin, plugins = [] }: {
  block: PrivateBlock; tool?: string | null; plugin?: string | null; plugins?: readonly { name: string; title?: string | null }[];
}) {
  // A read's card is From the read it carries (the sentinel's own record of which), then the other things the chat read; the gap card is from all of them.
  const read = isReadMatch(block), gap = isGapMatch(block);
  const labels = lessRepeated(read && block.match ? [readFromWords(block.match.source, plugins), ...block.sources.map((label) => sourceWords(label, plugins))]
    : block.sources.map((label) => sourceWords(label, plugins)));
  const shown = labels.slice(0, FROM_SHOWN), rest = labels.slice(FROM_SHOWN);
  const note = !read && !gap && block.match && block.match.source !== "shape" && block.sources.length === 0;
  const end = "min-w-0 rounded-[6px] bg-bg px-2.5 py-2 text-sm text-fg-dim";
  return (
    <div data-testid="private-blocks" className="mt-2">
      <div data-testid="private-flow" className="grid items-center gap-2 grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] max-nav:grid-cols-1">
        <div data-testid="private-from" className={end}>
          <span className="block text-meta text-fg-dimmer">From</span>
          {shown.length ? shown.map((label, i) => (
            <b key={i} className="block text-body font-semibold text-fg [overflow-wrap:anywhere]"><Shown text={label} /></b>
          )) : <b className="block text-body font-semibold text-fg">{note ? FROM_NOTES : FROM_NOTHING}</b>}
          {rest.length ? (
            <Fold label={`${rest.length} more`} className="mt-1 text-xs text-fg-dim">
              {rest.map((label, i) => <span key={i} className="block [overflow-wrap:anywhere]"><Shown text={label} /></span>)}
            </Fold>
          ) : null}
        </div>
        <span aria-hidden className="justify-self-center text-sent max-nav:rotate-90"><Icon name="arrow-right" size={16} /></span>
        <div data-testid="private-to" className={end}>
          <span className="block text-meta text-fg-dimmer">To</span>
          <b className="block font-mono text-body font-semibold text-fg [overflow-wrap:anywhere]">
            <Shown text={block.host || "a host the guard did not name"} />
          </b>
          {tool ? <span className="block [overflow-wrap:anywhere]"><Shown text={toWords(tool, plugin, plugins)} /></span> : null}
        </div>
      </div>
      <p className="m-0 mt-3 text-sm font-semibold text-fg-dim">What leaves</p>
      <ul data-testid="private-leaves" className="m-0 mt-1.5 grid list-none gap-1.5 p-0 text-body text-fg">
        {block.leaves.map((line, i) => (
          <li key={i} className="flex items-baseline gap-2 [overflow-wrap:anywhere]">
            <span aria-hidden className="size-1.5 shrink-0 -translate-y-px rounded-full bg-sent" />
            <span><Shown text={line} /></span>
          </li>
        ))}
      </ul>
      {/* What this kind of card is, in the words the promise is made in: it never says nothing left. */}
      {read ? <p data-testid="private-read-promise" className="m-0 mt-2 text-sm text-fg-dim">{READ_PROMISE}</p> : null}
      {gap ? <p data-testid="private-gap-words" className="m-0 mt-2 text-sm text-fg-dim">{GAP_WORDS}</p> : null}
    </div>
  );
}
