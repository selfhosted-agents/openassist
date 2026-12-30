/* Customize, as the prototype draws it: what the space shows, a row for the quick asks and one for each block (its name, where it reads from, and a switch), then the space's
 * name, and Done. Each switch is saved as it is turned, and the name when the box is left or Done is pressed (`layout.ts`), so Done only closes. A name the owner gave is the page's
 * title and the rail's; clearing the box gives the manifest's back. Beyond the prototype, and because a space with no block could never get one: a row's ⋯ moves the block up or down
 * or takes it off the page, "Add a block" lists what the build can give this space and does not have yet (`arrange.ts`), and a space can be removed from here (its chats and the
 * notes in its memory area stay). */
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import type { SpaceBlockDef, SpaceBlocks, SpaceOffer, SpaceRow } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { TITLE_MAX, spacesChanged } from "../../kernel/lib/spaces";
import { Field, Toggle } from "../../kernel/ui/Field";
import { Icon } from "../../kernel/ui/Icon";
import { Button, Fold } from "../../kernel/ui/kit";
import { Sheet } from "../../kernel/ui/Sheet";
import { Said, errorText } from "../../kernel/ui/feedback";
import { blockTitle } from "../../kernel/ui/SpaceBlock";
import { useArrange, type Arrange } from "./arrange";
import { ASKS, type Layout } from "./layout";
import type { Plugins } from "./known";
import { CUSTOMIZE } from "./words";

function Option({ id, title, note, layout, more, open, children }: {
  id: string; title: string; note: string; layout: Layout; more?: () => void; open?: boolean; children?: React.ReactNode;
}) {
  return (
    <li className="border-t border-line first:border-t-0">
      <div className="flex items-center gap-3 px-4 py-3.5">
        <div className="min-w-0 flex-1">
          <div className="break-words text-lead font-medium text-fg">{title}</div>
          <div className="break-words text-body text-fg-dim">{note}</div>
        </div>
        <Toggle label={title} labelHidden checked={!layout.hide.includes(id)} onChange={(shown) => layout.toggle(id, shown)} />
        {more ? (
          <button type="button" onClick={more} aria-label={CUSTOMIZE.menu(title)} aria-expanded={open} title={CUSTOMIZE.menu(title)}
            className="grid size-8 shrink-0 cursor-pointer place-items-center rounded-sm border-0 bg-transparent text-fg-dimmer hover:bg-surface-2 hover:text-fg max-nav:size-11">
            <Icon name="more" size={18} />
          </button>
        ) : null}
      </div>
      {children}
    </li>
  );
}

/** Where a block reads from, in the owner's words. */
function noteOf(block: SpaceBlockDef, view: SpaceBlocks, plugins: Plugins, files: string | null): string {
  if (block.waits) return CUSTOMIZE.waitsOn(block.waits.on);
  if (block.app) return CUSTOMIZE.opens;
  if (block.feed?.startsWith("files-")) return CUSTOMIZE.files(files ? plugins.of(files).title : "Files");
  if (block.feed) return CUSTOMIZE.here;
  const rule = view.watch.find((w) => w.id === block.from);
  return CUSTOMIZE.from(rule ? plugins.of(rule.plugin).title : "a connector");
}

function Moves({ block, index, count, arrange }: { block: SpaceBlockDef; index: number; count: number; arrange: Arrange }) {
  const busy = arrange.busy !== null;
  return (
    <div className="flex flex-wrap gap-2 px-4 pb-3.5">
      <Button size="xs" disabled={busy || index === 0} title={index === 0 ? "It is the first widget" : CUSTOMIZE.up} onClick={() => arrange.move(block.id, -1)}>
        <span className="inline-flex items-center gap-1"><Icon name="chevron-up" size={12} />{CUSTOMIZE.up}</span>
      </Button>
      <Button size="xs" disabled={busy || index === count - 1} title={index === count - 1 ? "It is the last widget" : CUSTOMIZE.down} onClick={() => arrange.move(block.id, 1)}>
        <span className="inline-flex items-center gap-1"><Icon name="chevron-down" size={12} />{CUSTOMIZE.down}</span>
      </Button>
      <Button size="xs" ghost busy={arrange.busy === block.id} disabled={busy} title={CUSTOMIZE.remove} onClick={() => arrange.remove(block.id)}>{CUSTOMIZE.remove}</Button>
    </div>
  );
}

/** Whether the space uses this plugin: its sources are `checked:<name>`, `registry:<name>` and the like, and an offer names the plugin by the bare name. */
const uses = (row: SpaceRow, plugin: string): boolean => row.plugins.some((source) => source === plugin || source.slice(source.indexOf(":") + 1) === plugin);

/** The widgets of plugins this space does not use, one line a plugin: they are not offered as an Add (a widget of a plugin that is not here would be a widget that is empty), but under
 *  the way to get them, the space's Plugins tab. */
function MoreFromPlugins({ row, offers, plugins }: { row: SpaceRow; offers: SpaceOffer[]; plugins: Plugins }) {
  const by = new Map<string, string[]>();
  for (const offer of offers) by.set(offer.plugin!, [...(by.get(offer.plugin!) ?? []), offer.title]);
  return (
    <Fold label={CUSTOMIZE.morePlugins(offers.length)} className="mt-3" testId="more-widgets">
      <ul aria-label={CUSTOMIZE.morePlugins(offers.length)} className="m-0 mt-2 list-none overflow-hidden rounded-l border border-line p-0">
        {[...by].map(([plugin, titles]) => (
          <li key={plugin} className="flex items-center gap-3 border-t border-line px-4 py-3 first:border-t-0">
            <div className="min-w-0 flex-1">
              <div className="break-words text-lead font-medium text-fg">{plugins.of(plugin).title}</div>
              <div className="break-words text-body text-fg-dim">{titles.join(" · ")}</div>
            </div>
            <Button size="xs" to={`/spaces/${encodeURIComponent(row.name)}/plugins`} label={`${CUSTOMIZE.addPlugin} ${plugins.of(plugin).title}`}>{CUSTOMIZE.addPlugin}</Button>
          </li>
        ))}
      </ul>
    </Fold>
  );
}

function Offers({ row, arrange, plugins }: { row: SpaceRow; arrange: Arrange; plugins: Plugins }) {
  const all: SpaceOffer[] = arrange.offers.data?.offers ?? [];
  if (arrange.offers.error && !arrange.offers.data) return <p role="alert" className="m-0 mt-2 text-body text-fg-dim">{`The widgets to add could not be read: ${arrange.offers.error}`}</p>;
  if (!arrange.offers.data) return null;
  /* ONLY THIS SPACE'S OWN: its own feeds, its apps and the widgets of the plugins it uses. The rest wait under the way to get their plugin. */
  const offers = all.filter((offer) => !offer.plugin || uses(row, offer.plugin));
  const elsewhere = all.filter((offer) => offer.plugin && !uses(row, offer.plugin));
  if (!offers.length) return <><p className="m-0 mt-2 text-body text-fg-dimmer">{CUSTOMIZE.addNone}</p>{elsewhere.length ? <MoreFromPlugins row={row} offers={elsewhere} plugins={plugins} /> : null}</>;
  return (
    <>
    <ul aria-label={CUSTOMIZE.add} className="m-0 mt-2 list-none overflow-hidden rounded-l border border-line p-0">
      {offers.map((offer) => {
        const needs = offer.plugin && offer.installed === false ? CUSTOMIZE.needs : null;
        const note = offer.waits ? CUSTOMIZE.waitsOn(offer.waits.on) : offer.app ? CUSTOMIZE.opens : offer.plugin ? CUSTOMIZE.from(plugins.of(offer.plugin).title) : offer.feed?.startsWith("files-") ? CUSTOMIZE.files("Files") : CUSTOMIZE.here;
        return (
          <li key={offer.id} className="flex items-center gap-3 border-t border-line px-4 py-3 first:border-t-0">
            <div className="min-w-0 flex-1">
              <div className="break-words text-lead font-medium text-fg">{offer.title}</div>
              <div className="break-words text-body text-fg-dim">{needs ? `${note} · ${needs}` : note}</div>
            </div>
            <Button size="xs" label={`${CUSTOMIZE.addOne} ${offer.title}`} busy={arrange.busy === offer.id} disabled={arrange.busy !== null} title={`${CUSTOMIZE.addOne} ${offer.title}`}
              onClick={() => arrange.add(offer.id)}>{CUSTOMIZE.addOne}</Button>
          </li>
        );
      })}
    </ul>
    {elsewhere.length ? <MoreFromPlugins row={row} offers={elsewhere} plugins={plugins} /> : null}
    </>
  );
}

function RemoveSpace({ row, title, onGone }: { row: SpaceRow; title: string; onGone: () => void }) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  /* The question opens at the foot of a sheet that scrolls: it is brought into view whole, or its two buttons sat under the sheet's edge on a short window. */
  const asked = useRef<HTMLDivElement | null>(null);
  useEffect(() => { if (asking) asked.current?.scrollIntoView?.({ block: "nearest" }); }, [asking]);
  const go = () => {
    setBusy(true);
    setSaid(null);
    api(`/spaces/${encodeURIComponent(row.name)}`, { method: "DELETE" })
      .then(() => { spacesChanged(); onGone(); })
      .catch((error: unknown) => { setSaid(CUSTOMIZE.notRemoved(errorText(error))); setBusy(false); });
  };
  if (!asking) return <Button ghost size="xs" onClick={() => setAsking(true)}>{CUSTOMIZE.removeSpace}</Button>;
  return (
    <div ref={asked} className="flex scroll-mb-4 flex-col gap-2" role="group" aria-label={CUSTOMIZE.removeAsk(title)}>
      <b className="text-ui font-semibold text-fg">{CUSTOMIZE.removeAsk(title)}</b>
      <span className="text-body text-fg-dim">{CUSTOMIZE.removeGoes}</span>
      <div className="flex flex-wrap gap-2">
        <Button size="xs" busy={busy} busyLabel={CUSTOMIZE.removing} onClick={go}>{CUSTOMIZE.removeYes}</Button>
        <Button size="xs" ghost disabled={busy} title={CUSTOMIZE.removeNo} onClick={() => setAsking(false)}>{CUSTOMIZE.removeNo}</Button>
      </div>
      <Said text={said} bad />
    </div>
  );
}

export default function Customize({ row, view, layout, plugins, changed, onClose }: {
  row: SpaceRow; view: SpaceBlocks; layout: Layout; plugins: Plugins; changed: () => void; onClose: () => void;
}) {
  const navigate = useNavigate();
  const arrange = useArrange(row.name, view, changed);
  const [moving, setMoving] = useState<string | null>(null);
  const seeded = layout.title ?? row.manifest_title;
  const [name, setName] = useState(seeded);
  /* A name is saved only when the owner changed it: a Done with the box untouched writes nothing. The server keeps a name only when it differs from the
     manifest's own, so putting that back clears it. */
  const sent = useRef<string | null>(null);
  const commit = () => {
    const next = name.trim();
    if (next === seeded || next === sent.current) return;     // leaving the box and pressing Done are one change, not two
    sent.current = next;
    layout.rename(next);
  };
  useEffect(() => { if (layout.said) sent.current = null; }, [layout.said]);   // a save that failed can be tried again
  const close = () => { commit(); onClose(); };
  return (
    <Sheet title={CUSTOMIZE.title(seeded)} description={CUSTOMIZE.hint} onClose={close} width="w-[min(30rem,92vw)]">
      <div className="px-4 py-4">
        {view.blocks.length || row.asks.length ? (
          <ul aria-label={CUSTOMIZE.list} className="m-0 list-none overflow-hidden rounded-l border border-line p-0">
            {row.asks.length ? <Option id={ASKS} title={CUSTOMIZE.asks} note={CUSTOMIZE.asksNote} layout={layout} /> : null}
            {view.blocks.map((block, i) => (
              <Option key={block.id} id={block.id} title={blockTitle(block)} layout={layout} note={noteOf(block, view, plugins, row.files)}
                more={() => setMoving(moving === block.id ? null : block.id)} open={moving === block.id}>
                {moving === block.id ? <Moves block={block} index={i} count={view.blocks.length} arrange={arrange} /> : null}
              </Option>
            ))}
          </ul>
        ) : null}
        <h3 className="m-0 mt-5 text-ui font-semibold text-fg">{CUSTOMIZE.add}</h3>
        <Offers row={row} arrange={arrange} plugins={plugins} />
        <Said text={arrange.said} bad />
        <div className="mt-4">
          <Field label={CUSTOMIZE.name} value={name} maxLength={TITLE_MAX} onChange={(e) => setName(e.target.value)} onBlur={commit}
            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); close(); } }} />
        </div>
        <Said text={layout.said} bad />
        <div className="mt-5 border-t border-line pt-4">
          <RemoveSpace row={row} title={layout.title ?? row.manifest_title} onGone={() => { onClose(); navigate("/spaces"); }} />
        </div>
      </div>
      {/* Done stays at the sheet's foot while the rows scroll: a space with six widgets pushed it under the edge of a 768px-high window (e2e/space.spec.ts SP3). */}
      <div data-testid="customize-foot" className="sticky bottom-0 flex justify-end border-t border-line bg-surface px-4 py-3"><Button primary onClick={close}>{CUSTOMIZE.done}</Button></div>
    </Sheet>
  );
}
