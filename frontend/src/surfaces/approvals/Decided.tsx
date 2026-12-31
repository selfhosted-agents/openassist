/* Decided today: the decisions already taken, newest first, behind the server's cursor. A page is read, and the next only while every
 * decision on it is from today; an older one ends the list, and Activity holds the rest. The filters hold on every page. A decision is
 * told in the card's own words (`decidedAs`), and every value of its row is text. */
import { useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import type { Approval, HistoryPage } from "../../kernel/lib/approvaltypes";
import { cardHeadline } from "../../kernel/lib/cardframe";
import { isInstallCard } from "../../kernel/shell/cardWords";
import { clip } from "../../kernel/lib/format";
import { pluginName, shortTool, type Named } from "../../kernel/lib/pluginName";
import { clock } from "../../kernel/ui/clock";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Button, Pill } from "../../kernel/ui/kit";
import { PluginAvatar } from "../../kernel/ui/PluginAvatar";
import { Shown } from "../../kernel/ui/Shown";
import { Loaded } from "../../kernel/ui/State";
import { decidedReach, decidedTag, decidedTitle, DECIDED, NOTHING_TODAY, PAGE, PERMISSIONS, readOf, type Filters } from "./words";

/** The most of a call's first row a history row draws. */
const CALL_CHARS = 160;

/** The call's first row as its box drew it, past the gateway's `tool(keys)` opener, which names the tool and not what it was asked to do. */
function callOf(row: Approval): string {
  const text = row.preview?.action || row.input_digest || "";
  const head = cardHeadline(text, row.tool).trim();
  if (!row.tool || !head.startsWith(`${row.tool}(`) || !head.endsWith(")")) return head;
  const rows = text.split("\n");
  return (rows[rows.findIndex((r) => r.trim() === head) + 1] ?? "").trim();
}

const today = (ms: number | null | undefined) => Boolean(ms) && new Date(ms!).toDateString() === new Date().toDateString();

function Row({ row, plugins }: { row: Approval; plugins: Named[] }) {
  const plugin = row.plugin ? pluginName(row.plugin, plugins) : null;
  const tag = decidedTag(row);
  const reach = decidedReach(row);
  /* The tool column of an install holds the word `plugin`, which is no tool. */
  const title = decidedTitle(row, plugins);
  /* Said once: a row titled by its tool does not say the tool again under it. */
  const named = row.tool && row.kind !== "plugin_install" ? shortTool(row.tool, row.plugin) : null;
  const tool = named && !title.startsWith(named) ? named : null;
  /* THE CALL ITSELF: a title in the rule's words says why it asked, not what was asked. Its first row as the card's box drew it (the
     gateway's rendering, redacted there), unless the title already says it. */
  /* AN INSTALL IS TITLED IN WORDS ("Install Filesystem") AND HAS NO CALL TO SHOW: its record is the job's JSON, which no one reads. */
  const call = isInstallCard(row) ? "" : clip(callOf(row), CALL_CHARS);
  const callShown = call && !title.includes(call.slice(0, CALL_CHARS / 4)) ? call : null;
  return (
    <li data-testid="history-row" data-approval={row.id} className="flex items-center gap-3 border-t border-line px-4 py-3 first:border-t-0">
      <PluginAvatar name={plugin} />
      <div className="min-w-0 flex-1">
        <p className="m-0 text-ui font-medium text-fg [overflow-wrap:anywhere]"><Shown text={title} /></p>
        {callShown ? <p data-testid="history-call" className="m-0 font-mono text-meta text-fg-dim [overflow-wrap:anywhere]"><Shown text={callShown} /></p> : null}
        {plugin || tool || reach ? (
          <p className="m-0 text-body text-fg-dim [overflow-wrap:anywhere]">
            {plugin ? <Shown text={plugin} /> : null}
            {tool ? <>{plugin ? " · " : null}<span className="font-mono"><Shown text={tool} /></span></> : null}
            {reach ? <>{plugin || tool ? " · " : null}{reach}</> : null}
          </p>
        ) : null}
      </div>
      <Pill tone={tag.stop ? "stop" : "neutral"}>{tag.words}</Pill>
      <span className="shrink-0 whitespace-nowrap text-body tnum text-fg-dimmer">{row.decided_at ? clock(row.decided_at) : "—"}</span>
    </li>
  );
}

export function Decided({ held, plugins }: { held: Filters; plugins: Named[] }) {
  const query = `${readOf(held, "history")}&limit=${PAGE}`;
  const moved = useRevision("approvals");
  const first = useResource<HistoryPage>(() => api<HistoryPage>(`/approvals?${query}`), [query, moved]);
  /* The pages after the first, kept only against the read they were made from: a read made again starts over. */
  const [more, setMore] = useState<{ of: HistoryPage; items: Approval[]; cursor: string | null } | null>(null);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);

  const next = (page: HistoryPage, shown: Approval[], cursor: string) => {
    setBusy(true);
    setSaid(null);
    api<HistoryPage>(`/approvals?${query}&cursor=${encodeURIComponent(cursor)}`)
      .then((got) => setMore({ of: page, items: [...shown, ...got.items], cursor: got.cursor }))
      .catch((e: unknown) => setSaid(`Could not read more: ${errorText(e)}`))
      .finally(() => setBusy(false));
  };
  return (
    <section aria-labelledby="decided-today" className="flex flex-col gap-2.5">
      {/* The heading holds its link, as the prototype's does (and Today's): one heading, named by its title and its way on. */}
      <h2 id="decided-today" className="m-0 flex items-center gap-2 text-title font-semibold text-fg">
        {DECIDED}
        <Link to={PERMISSIONS.to} className="ml-auto text-body font-medium text-brand no-underline hover:underline">{PERMISSIONS.label}</Link>
      </h2>
      <Loaded resource={first} read="your decisions" skeleton={3} skeletonShape="row">
        {(page) => {
          const from = more && more.of === page ? more : { items: page.items, cursor: page.cursor };
          const rows = from.items.filter((row) => today(row.decided_at));
          /* Nothing decided is one quiet line under the heading, not a second empty block under the queue's. */
          if (!rows.length) return <p className="m-0 text-body italic text-fg-dimmer">{NOTHING_TODAY}</p>;
          /* A page with an older decision on it ends the list: the cursor only leads further back. */
          const further = from.cursor && rows.length === from.items.length ? from.cursor : null;
          return (
            <div className="flex flex-col gap-3">
              <ul aria-label="decided" className="m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest">
                {rows.map((row) => <Row key={row.id} row={row} plugins={plugins} />)}
              </ul>
              {further ? <div><Button busy={busy} onClick={() => next(page, from.items, further)}>Load more</Button></div> : null}
              <Said text={said} bad />
            </div>
          );
        }}
      </Loaded>
    </section>
  );
}
