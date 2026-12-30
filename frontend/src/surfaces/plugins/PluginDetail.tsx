/* `/plugins/<name>`: one plugin, from `GET /plugins/{name}`. On the left, what it needs from you first (its Folders or Account, `Lead`), one line of where its
 * tools stand with the switches folded behind Change, and its recent calls; on the right, an aside of its access
 * (`Access`, whose Folders row is where the owner changes the folders it was given), where it came from (`SourceCard`), its room, the spaces that use it (`UsedIn`) and, last, Remove; this page draws what the console and the sentinel agree on and composes none of it.
 *
 * The head also holds the plugin's On/Off switch (`Switch`, `PUT /plugins/{name}/switch`): Off writes every tool Off and stops its room, On puts the tools back where they stood.
 *
 * A sign-in the vault does not hold is started from the banner above the cards (`NeedsSignIn`, `POST /plugins/{name}/connect`). The broker's
 * refusal of a start comes with the read (`last_refusal`): drawn above the cards when there is one, and not at all when there is none. */
import { useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";

import { useAnchor } from "../../kernel/lib/anchor";
import { api } from "../../kernel/lib/api";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { visible } from "../../kernel/lib/visible";
import { ChangeLines } from "../../kernel/ui/ChangeLines";
import { Button, Fold, Page } from "../../kernel/ui/kit";
import { PluginAvatar } from "../../kernel/ui/PluginAvatar";
import { Shown } from "../../kernel/ui/Shown";
import { Empty, Loaded } from "../../kernel/ui/State";
import { TierMark } from "../../kernel/ui/Tier";
import { Access, NeedsToken } from "./Access";
import { KeyRefusedBanner } from "./KeyRefused";
import { LimitedSignIn, NeedsSignIn, SetupSteps } from "./SignIn";
import { CallsCard } from "./Calls";
import { RefusedCard } from "./Refused";
import { RemovedCard, RemoveSlot } from "./Remove";
import { remember, seenRow } from "./PluginRow";
import { Side } from "./Side";
import { SourceCard, UsedIn, trustOf } from "./Source";
import { PluginSwitch, SwitchSaid } from "./Switch";
import { PLUGIN_GONE, titleOf } from "./words";
import { RoomCard } from "./Room";
import { Says, State, roomState } from "./State";
import { useRooms } from "../../kernel/lib/rooms";
import { ImageLine, Lead, ToolsLine } from "./Lead";
import { ToolTest } from "./ToolTest";
import { UpdateButton } from "./Update";
import type { Left, Plugin, PluginDetail as Detail } from "./types";

/** What the head draws: a list row, or the page's own read once it lands. */
type Head = Omit<Plugin, "tier"> & { tier?: unknown; tier_reason?: string };

/* Keyed on the name: the router keeps this route mounted when only `:name` changes, and what the owner opened or was told about one plugin
 * (the Remove panel, a removal's `left`) is no word about the next. */
export default function PluginDetail() {
  const { name = "" } = useParams();
  return <PluginPage key={name} name={name} />;
}

function PluginPage({ name }: { name: string }) {
  const navigate = useNavigate();
  /* `?pick=folder`: Install sends a plugin that has no folder here, with the picker open. */
  const pick = useSearchParams()[0].get("pick") === "folder";
  /* A card the owner decides elsewhere can move a tool, so the page reads again when approvals move. */
  const approvals = useRevision("approvals");
  const rooms = useRooms();
  const found = useResource<Detail>(() => api<Detail>(`/plugins/${encodeURIComponent(name)}`), [name, approvals]);
  const plugin = found.data;
  /* THE HEAD IS THE LIST'S ROW until the page's own read lands: the row the list drew, or a read of the list when the page was opened by its address. */
  const listed = useResource<Plugin | null>(() => (seenRow(name) ? Promise.resolve(null) : api<Plugin[]>("/plugins").then((rows) => remember(rows).find((r) => r.name === name) ?? null)), [name]);
  const head: Head | undefined = plugin ?? seenRow(name) ?? listed.data ?? undefined;
  /* A chat's notice links to a place on this page (`#plugin-files`, `#plugin-sign-in`, `?tools#plugin-tools`, `core/runs/notices.py`): it lands there once drawn. */
  useAnchor(Boolean(plugin));
  /* What a removal left undone, held here and not under `Loaded`: the page is read again once the plugin is gone, and that read is a 404. */
  const [left, setLeft] = useState<Left[] | null>(null);
  /* What the On/Off switch last said (the rooms it stopped, or why it did not take), drawn under the head until the next tap. */
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null);
  /* The slug's title until a row arrives, by the rule the server titles a row by, so the head does not change its word; a name nothing has is not titled. The head is
     plain text, so it is written out (`visible`): a character that acts in a title cannot reorder what the page appears to name. */
  const gone = found.notFound && left === null;
  const title = gone ? PLUGIN_GONE.title : visible(head?.title ?? titleOf(name));
  const actions = head && left === null && !gone ? (
    <>
      <State plugin={head} compact room={roomState(rooms.by, head.name)} />
      {head.update ? <UpdateButton name={name} to={head.update.to} installed={head.version} /> : null}
      {plugin && typeof plugin.on === "boolean" ? (
        <PluginSwitch name={name} title={title} on={plugin.on} onSaid={setSaid} reload={() => { found.reload(); rooms.reload(); }} />
      ) : null}
    </>
  ) : undefined;
  return (
    <Page title={title} subtitle={head?.blurb && !gone ? visible(head.blurb) : undefined} actions={actions} lead={gone ? undefined : <PluginAvatar name={title} large />}>
      {left !== null ? <RemovedCard title={title} left={left} /> : gone ? (
        <Empty title={PLUGIN_GONE.says} hint={PLUGIN_GONE.hint} action={<Button to="/plugins">{PLUGIN_GONE.open}</Button>} />
      ) : (
        <div className="flex flex-col gap-gap">
          {head ? <Says plugin={head} /> : null}
          <SwitchSaid said={said} />
          {plugin ? (
            <>
              <ImageLine name={plugin.name} image={plugin.image} reload={found.reload} />
              {plugin.last_refusal ? <RefusedCard refusal={plugin.last_refusal} name={plugin.name} reload={found.reload} /> : null}
              <KeyRefusedBanner plugin={plugin} />
              <NeedsToken plugin={plugin} />
              <NeedsSignIn plugin={plugin} reload={found.reload} />
              <LimitedSignIn plugin={plugin} reload={found.reload} />
              <SetupSteps plugin={plugin} />
            </>
          ) : null}
          <div className="grid grid-cols-1 items-start gap-gap min-[64rem]:grid-cols-[minmax(0,1fr)_18.75rem]">
            <div className="flex min-w-0 flex-col gap-gap">
              {/* WHAT IT NEEDS FROM YOU LEADS: its folders or its account, then one line of where its tools stand, the list folded behind Change. Each card below is its own read. */}
              <Loaded resource={found} read="this connector" skeleton={2} skeletonShape="card">
                {(one) => (
                  <div className="flex flex-col gap-gap">
                    <Lead plugin={one} pick={pick} />
                    <ToolsLine plugin={one} reload={found.reload} />
                    <ToolTest key={one.tools.map((t) => `${t.name}:${t.testable ? 1 : 0}`).join(",")} plugin={one} onTested={found.reload} />
                  </div>
                )}
              </Loaded>
              <CallsCard plugin={name} />
              {/* What the owner changed stays one tap away, under the calls: the lines are kept whether or not they are read. */}
              {plugin?.changes?.length ? <Fold label={`What you changed · ${plugin.changes.length}`}><div className="mt-3"><ChangeLines lines={plugin.changes} /></div></Fold> : null}
            </div>
            <aside className="flex min-w-0 flex-col gap-4">
              {plugin ? <><Access plugin={plugin} /><SourceCard plugin={plugin} /></> : head ? <Glance row={head} /> : null}
              {head ? <RoomCard plugin={head} rooms={rooms} /> : null}
              <UsedIn source={head?.source} />
              {plugin ? <RemoveSlot plugin={{ name, title: plugin.title }} onRemoved={(steps) => (steps.length ? setLeft(steps) : navigate("/plugins", { state: { removed: plugin.title } }))} /> : null}
            </aside>
          </div>
        </div>
      )}
    </Page>
  );
}

/** What the list's row says of the risk and the source while the page's own read is on its way: the Access and Source cards take its place once it lands. */
function Glance({ row }: { row: Head }) {
  return (
    <Side title="Source">
      {typeof row.tier === "string" ? <p className="m-0 mb-1.5"><TierMark tier={row.tier} reason={row.tier_reason} /></p> : null}
      <p data-testid="plugin-trust" className="m-0 text-ui text-fg-dim"><Shown text={trustOf(row)} /></p>
    </Side>
  );
}
