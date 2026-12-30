/* One plugin of the list, as the prototype draws it: its tile, name and the checked list's one line about it, the spaces that use it, its tier and its state. An install
 * still on its way has a row with the step it is on, whose way on is a link to the install's page. The whole row opens the plugin: the title's link stretches over it,
 * and the links inside the row lift above that stretch. A word that would be a second link to the same page (the update on offer) is not a link: the title's link is the row's one
 * stop for it, and says the update in its description. What a plugin's tools stand at, its version and its calls are on its page, not here. */
import { useId } from "react";
import { Link } from "react-router-dom";

import type { SpaceRow } from "../../contract/wire";
import { Icon } from "../../kernel/ui/Icon";
import { TAP } from "../../kernel/ui/kit";
import { PluginAvatar } from "../../kernel/ui/PluginAvatar";
import { Shown } from "../../kernel/ui/Shown";
import { SpaceTag } from "../../kernel/ui/SpaceTag";
import { TierMark } from "../../kernel/ui/Tier";
import { KeyRefusedTag } from "./KeyRefused";
import { State, type RoomState } from "./State";
import type { Plugin } from "./types";
import { ASKS_SHOWN, NEEDS_FOLDER, OFFER_SAME_ROW, SENTINEL_SILENT, STEP_WORDS, TRY_ASKING, WAITING_OK, updateTo } from "./words";

/* The list's rows as last read: a plugin's page draws its head, line, risk and source from its row at once while its own read is on its way. */
const seen = new Map<string, Plugin>();
export const remember = (rows: readonly Plugin[]): Plugin[] => { for (const row of rows) seen.set(row.name, row); return [...rows]; };
export const seenRow = (name: string): Plugin | undefined => seen.get(name);

export function PluginRow({ plugin, spaces, room }: { plugin: Plugin; spaces: readonly SpaceRow[]; room: RoomState }) {
  const onItsWay = plugin.job !== undefined && (plugin.state === "installing" || plugin.state === "needs_accept");
  const used = spaces.filter((space) => space.plugins.includes(plugin.name));
  const offer = plugin.update ? updateTo(plugin.version, plugin.update.to) : null;
  const updateId = useId();
  /* A SENTENCE FOR A STATE (off, drift) GOES UNDER THE NAME ON A PHONE: in the state column its width took the name's, and the name was drawn at no width
     under it. From a tablet up the columns have the room. */
  const says = !onItsWay && (plugin.state === "off" || plugin.state === "drift");
  /* THE "NOW TRY THIS" STEP: what the plugin lets you ask, on a plugin that is installed and can answer. */
  const asks = plugin.state === "installed" && !plugin.needs_folder ? (plugin.examples ?? []).slice(0, ASKS_SHOWN) : [];
  return (
    <li className="relative grid min-h-[3.5rem] grid-cols-[auto_minmax(0,1fr)_auto_auto] items-center gap-x-3 gap-y-1 border-t border-line px-4 py-3 first:border-0
      hover:bg-surface-2 sm:grid-cols-[auto_minmax(0,1fr)_auto_auto_auto_auto]">
      <PluginAvatar name={plugin.title} />
      <div className="min-w-0">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          {onItsWay ? <b className="min-w-0 truncate text-body font-semibold text-fg" title={plugin.name}>{plugin.title}</b> : (
            <Link to={`/plugins/${encodeURIComponent(plugin.name)}`} title={plugin.name} aria-describedby={plugin.update ? updateId : undefined}
              className="min-w-0 truncate text-body font-semibold text-fg no-underline after:absolute after:inset-0 hover:underline">{plugin.title}</Link>
          )}
          {/* The tier is a column from a tablet up; on a phone it is here, beside the name, so the row never drops what the plugin may reach. */}
          {plugin.tier ? <span data-testid="tier-phone" className="sm:hidden"><TierMark tier={plugin.tier} reason={plugin.tier_reason} /></span> : null}
          {plugin.update ? (
            <span id={updateId} data-testid="plugin-update" className="text-meta text-signal">{offer ? `update to ${offer}` : OFFER_SAME_ROW}</span>
          ) : null}
        </div>
        {onItsWay ? (
          <p className="m-0 mt-0.5 text-meta text-fg-dim">
            <Link to={`/plugins/install/${encodeURIComponent(plugin.job!)}`} className={`relative text-brand no-underline hover:underline ${TAP}`}>
              {/* A FILED CARD IS THE OWNER'S TURN, whatever step ran last (an install settles on its card with the step it pulled on): "Waiting for your OK", never "Pulling the image". */}
              {plugin.state === "needs_accept" ? WAITING_OK : STEP_WORDS[plugin.step ?? ""] ?? plugin.step}
            </Link>
          </p>
        ) : plugin.blurb ? <p className="m-0 mt-0.5 text-meta text-fg-dim"><Shown text={plugin.blurb} /></p> : null}
        {asks.length ? (
          <p data-testid="plugin-asks" className="m-0 mt-0.5 text-meta text-fg-dimmer">
            {TRY_ASKING}: {asks.map((ask, i) => <span key={ask}>{i ? " · " : ""}<q><Shown text={ask} /></q></span>)}
          </p>
        ) : null}
        {plugin.sentinel === "unreachable" ? <p className="m-0 mt-0.5 text-meta text-fg-dimmer">{SENTINEL_SILENT}</p> : null}
        {/* On a phone the refused key is under the name, where the row has room for it; from a tablet up it sits by the state. */}
        {plugin.key_refused ? <p className="m-0 mt-1 sm:hidden"><KeyRefusedTag plugin={plugin} /></p> : null}
      </div>
      <span aria-label={used.length ? "used in" : undefined} className="relative flex flex-wrap justify-end gap-1 max-sm:hidden">
        {used.map((space) => <SpaceTag key={space.name} name={space.name} title={space.title} hue={space.hue} />)}
      </span>
      <span className="max-sm:hidden">{plugin.tier ? <TierMark tier={plugin.tier} reason={plugin.tier_reason} /> : null}</span>
      <span data-testid="plugin-state"
        className={`flex flex-wrap items-center justify-end gap-2 ${says ? "max-sm:col-span-3 max-sm:col-start-2 max-sm:row-start-2 max-sm:justify-start" : ""}`}>
        <State plugin={plugin} room={room} />
        <span className="max-sm:hidden"><KeyRefusedTag plugin={plugin} /></span>
        {plugin.needs_folder ? (
          <Link to={`/plugins/${encodeURIComponent(plugin.name)}?pick=folder`} data-testid="needs-folder"
            className={`relative text-meta text-signal no-underline hover:underline ${TAP}`}>{NEEDS_FOLDER}</Link>
        ) : null}
        {plugin.waiting ? <Link to={`/approvals?plugin=${encodeURIComponent(plugin.name)}`} className={`relative text-meta text-signal no-underline hover:underline ${TAP}`}>{plugin.waiting} waiting</Link> : null}
      </span>
      {onItsWay ? <span /> : <Icon name="chevron-right" size={16} className={`text-fg-dimmer ${says ? "max-sm:col-start-4 max-sm:row-start-1" : ""}`} />}
    </li>
  );
}
