/* `/approvals`: every card waiting on the owner from any source, cards with no conversation included, and today's decisions below. The
 * cards are the thread's own approval card, so a tap, a key and an `always` confirm behave as they do there; this page adds the list, the
 * way on from a card to the turn or the install page it belongs to, and J K with the card's Y T N (a switch in Settings turns them off). The address can
 * narrow it (`?plugin=`, `kind`, `conversation=none`), which a plugin row's "1 waiting" does. */
import { useSearchParams } from "react-router-dom";

import type { HeldPlan } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import type { Approval } from "../../kernel/lib/approvaltypes";
import { pluginName } from "../../kernel/lib/pluginName";
import { usePluginNames } from "../../kernel/lib/pluginNames";
import { useSharedNeedsYou } from "../../kernel/lib/needsyou";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { Button, Page } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { Decided } from "./Decided";
import { Missing, missingOf, type Waiting } from "./Missing";
import { Paused } from "./Paused";
import { Plans } from "./Plans";
import { Queue } from "./Queue";
import { filtersOf, KIND_WORDS, narrowed, NO_CONVERSATION, paramsOf, readOf, waitingLine } from "./words";

/** The card an address names, `?card=41`: a whole number, or none. */
const cardOf = (q: URLSearchParams): number | null => {
  const id = Number(q.get("card"));
  return Number.isInteger(id) && id > 0 ? id : null;
};

export default function Approvals() {
  const [params, setParams] = useSearchParams();
  const held = filtersOf(params);
  const filtered = narrowed(held);
  const query = readOf(held, "pending");
  const moved = useRevision("approvals");
  const rows = useResource<Approval[]>(() => api<Approval[]>(`/approvals?${query}`), [query, moved]);
  /* The cards the owner denied whose run is still paused: no longer in the queue, still counted in the badge, so they are counted in the line under the title. */
  const pausedQuery = readOf(held, "paused");
  const paused = useResource<Approval[]>(() => api<Approval[]>(`/approvals?${pausedQuery}`), [pausedQuery, moved]);
  /* The plans held for the owner's yes: no card either, and counted in the badge too, so the line under the title counts them. A narrowed list (a plugin, a kind) is of cards, so it holds none. */
  const ranMoved = useRevision("runs");
  const plans = useResource<HeldPlan[]>(() => (filtered ? Promise.resolve([]) : api<HeldPlan[]>("/waiting/plans")), [filtered, moved, ranMoved]);
  const stuck = (Array.isArray(paused.data) ? paused.data.length : 0) + (!filtered && Array.isArray(plans.data) ? plans.data.length : 0);
  /* Every card that waits, for "N of M" while a filter narrows the list; the same read as `rows` when none does. */
  const everything = useResource<Approval[] | null>(() => (filtered ? api<Approval[]>("/approvals?state=pending") : Promise.resolve(null)), [filtered, moved]);
  /* The plugins' titles, so a card says "Google Workspace" and not its slug; a list that cannot be read leaves the slugs. */
  const plugins = usePluginNames();
  /* THE CONNECTORS THAT WAIT ON A TOKEN OR A FOLDER: the badge counts them, and they are no card, so the body lists them (`Missing`) and the empty queue steps aside for them. A narrowed list is of cards. */
  const waiting = useResource<Waiting[]>(() => (filtered ? Promise.resolve([]) : api<Waiting[]>("/plugins")), [filtered, moved]);
  const missing = filtered ? 0 : missingOf(waiting.data).length;
  const clear = () => setParams(paramsOf({ plugin: "", kind: "", none: false }));
  /* THE LINE UNDER THE TITLE SAYS THE BADGE'S NUMBER (`lib/needsyou`: the cards, the night's parked ones, a denied run still paused, a plan held for your yes and a plugin that waits on a token), so this page and the
     rail never disagree; the lists below it are each a part of it. Until that has answered, the cards this page holds. */
  const shared = useSharedNeedsYou();
  /* "Nothing waits on you" is said only when neither the lists here nor the number above them holds anything: a list that could not be read is not an empty one. */
  const more = stuck + missing > 0 || (!filtered && (shared ?? 0) > 0);
  return (
    <Page title="Approvals" subtitle={rows.data ? waitingLine(filtered ? rows.data.length + stuck : (shared ?? rows.data.length + stuck + missing), filtered ? (shared ?? (everything.data?.length ?? rows.data.length) + stuck) : undefined) : undefined}>
      <div className="flex flex-col gap-6">
        {filtered ? (
          <p className="m-0 flex flex-wrap items-center gap-3 text-body text-fg-dim">
            Only {[held.plugin && <Shown key="p" text={pluginName(held.plugin, plugins)} />, held.kind && KIND_WORDS[held.kind], held.none && NO_CONVERSATION.toLowerCase()]
              .filter(Boolean).map((part, i) => <span key={i}>{i ? " · " : ""}{part}</span>)}
            <Button size="xs" onClick={clear}>Show all</Button>
          </p>
        ) : null}
        {rows.data && rows.data.length === 0 && more ? null : <Queue rows={rows} filtered={filtered} clear={clear} plugins={plugins} card={cardOf(params)} />}
        <Paused paused={paused} plugins={plugins} />
        {filtered ? null : <Plans plans={plans} />}
        {filtered ? null : <Missing plugins={waiting} />}
        <Decided held={held} plugins={plugins} />
      </div>
    </Page>
  );
}
