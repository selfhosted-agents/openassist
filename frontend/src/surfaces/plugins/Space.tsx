/* The install card's Space section (`docs/specs/spaces.md`): what the space sets up, in the words a person says it. A space runs no code and installs no plugin, so the section says what it
 * shows and which plugins it suggests, and nothing is asked of it. Every value is the card's own, drawn through `Shown` and never cut: a card row is the agent container's to
 * rewrite until the tap refuses it, so a character that acts is written out as what it is. The exact reads (each watch rule's plugin, tool and arguments, which are what the
 * space will send) are one tap down, in a fold, so the card shows them whole without leading with them. */
import type { ReactNode } from "react";

import type { SpaceCard } from "../../contract/wire";
import { built } from "../../kernel/lib/spaces";
import { Fold } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { titleOf as idWords } from "../../kernel/ui/SpaceBlock";
import { titleOf, SPACE } from "./words";

const LABEL = "m-0 font-mono text-eyebrow uppercase text-fg-dimmer";

/** What the section counts: the widgets the space shows. */
export const spaceItems = (space: SpaceCard) => built(space.blocks).length;

function Group({ title, label, items }: { title: string; label: string; items: ReactNode[] }) {
  return items.length ? (
    <div>
      <h4 className={`${LABEL} mb-1`}>{`${title} · ${items.length}`}</h4>
      <ul aria-label={label} className="m-0 flex list-none flex-col gap-1 p-0">
        {items.map((item, i) => <li key={i} className="break-words">{item}</li>)}
      </ul>
    </div>
  ) : null;
}

const Said = ({ text }: { text: string }) => <span className="text-meta text-fg-dim"><Shown text={text} /></span>;
const Mono = ({ text }: { text: string }) => <span className="font-mono text-meta text-fg break-all"><Shown text={text} /></span>;

/** A plugin as the owner says it, from the source the space names it by: the checked list's name, a registry name's last part, or a package. */
export function pluginOf(source: string): string {
  const [kind, ...rest] = source.split(":");
  const name = rest.join(":");
  if (kind === "checked") return titleOf(name);
  if (kind === "registry") return titleOf(name.split("/").pop()!.replace(/^mcp-|-mcp$/g, ""));
  return SPACE.package;
}

/** Where a widget's rows come from, by its source: a plugin's read, one of the space's own lists, or a thing it waits on. */
function fromOf(space: SpaceCard, block: SpaceCard["blocks"][number]): string {
  if (block.waits) return SPACE.waits(block.waits.on);
  if (block.feed) return SPACE.feeds[block.feed.startsWith("files-") ? "files" : block.feed] ?? SPACE.own;
  const rule = space.watch.find((w) => w.id === block.from);
  return rule ? SPACE.from(titleOf(rule.plugin)) : SPACE.own;
}

/** A rule's arguments as the manifest spells them; none when it takes none. */
const argsOf = (args: Record<string, unknown>) => (Object.keys(args).length ? ` ${JSON.stringify(args)}` : "");

/** The plugins the space reads from, once each, in the order its rules name them. */
const readsFrom = (space: SpaceCard): string[] => [...new Set(space.watch.map((w) => titleOf(w.plugin)))];

export function SpaceBody({ space }: { space: SpaceCard }) {
  const reads = readsFrom(space);
  return (
    <div className="flex flex-col gap-3">
      <p className="m-0 text-meta text-fg-dimmer">{SPACE.intro}</p>
      <Group title="Widgets" label="widgets" items={built(space.blocks).map((b) => (
        <><span className="text-ui text-fg"><Shown text={b.title ?? idWords(b.id)} /></span><Said text={` · ${fromOf(space, b)}${b.today ? SPACE.today : ""}`} /></>))} />
      {reads.length ? <p className="m-0 text-meta text-fg-dim"><Shown text={SPACE.reads(reads)} /></p> : null}
      <Group title="Connectors it suggests" label="suggested connectors" items={space.plugins.map((source) => <Said text={pluginOf(source)} />)} />
      <Group title="Quick asks" label="quick asks" items={space.asks.map((ask) => <Said text={ask} />)} />
      {space.watch.length ? (
        <Fold label={SPACE.exact(space.watch.length)} labelClassName="text-meta font-medium text-fg-dimmer hover:text-fg">
          <ul aria-label="exact reads" className="m-0 mt-1 flex list-none flex-col gap-1 p-0">
            {space.watch.map((w) => (
              <li key={w.id} className="break-words"><Mono text={`${w.plugin} ${w.tool}${argsOf(w.args)}`} /><Said text={` · every ${w.every}`} /></li>
            ))}
          </ul>
        </Fold>
      ) : null}
    </div>
  );
}
