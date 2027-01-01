/* Memory › Stored: every tier on one page. The head says what is held and how much of it is yours; below it a search that reaches all the
 * tiers, a scope when there are spaces, and the tiers themselves (Pinned, About you, People, Areas, Recent), each a plate of claims that
 * shows twelve and asks for more. A claim the curator built from another nests under it. Every verb is told on the shell's toast, with Undo
 * when it wrote anything.
 *
 * A search and a scope ride the address (`?q=`, `?space=`) so a refresh lands on the same reading. */
import { Suspense, lazy, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";

import type { ClaimAnswer, SpaceRow } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { Icon } from "../../kernel/ui/Icon";
import { Button } from "../../kernel/ui/kit";
import { ClaimRow, type Acts } from "../../kernel/ui/claims/ClaimRow";
import { refusal, useClaimActs } from "../../kernel/ui/claims/ClaimActs";
import { LabelTag, Plate, Quiet } from "../../kernel/ui/claims/parts";
import { Failed, Skeleton } from "../../kernel/ui/State";

import { AreaSeals } from "./AreaSeals";
import { useMemory } from "./context";
import { useTier } from "./useTier";
import { LEGEND, SAID, STORED, TIERS, type Tier } from "./words";

const AddFact = lazy(() => import("./AddFact"));

function Hero() {
  const { totals } = useMemory();
  const t = totals.data;
  /* THE GROUPS ADD UP TO THE TOTAL: every fact carries one label, so the figures after "facts" are the labels the server counts, none left out. A label nothing carries is not drawn, except the three the legend names. */
  const facts: [string, number | undefined][] = [
    ["facts", t?.claims], ["yours", t?.own], ["from others", t?.outside], ["from a page or the assistant", t?.tainted],
    ...((t?.imported ?? 0) > 0 ? [["imported", t?.imported] as [string, number | undefined]] : []),
    ...((t?.unlabeled ?? 0) > 0 ? [["no label", t?.unlabeled] as [string, number | undefined]] : [])];
  return (
    <section aria-label="what is held"
      className="mb-5 grid gap-4 rounded-l bg-surface p-5 shadow-rest nav:grid-cols-[minmax(0,1fr)_auto] nav:items-center">
      <div>
        <h2 className="m-0 text-sheet font-bold text-fg">{STORED.title}</h2>
        <p className="m-0 mt-1 text-ui text-fg-dim">{STORED.promise}</p>
      </div>
      <dl className="m-0 flex flex-wrap gap-x-6 gap-y-2">
        {facts.map(([label, n]) => (
          <div key={label} className="flex flex-col-reverse">
            <dt className="text-body text-fg-dimmer">{label}</dt>
            <dd className="m-0 text-sheet font-bold tnum text-fg">{n ?? "—"}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

export function Stored() {
  const { version, changed, say } = useMemory();
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const space = params.get("space") ?? "";
  const [typed, setTyped] = useState(q);
  const [adding, setAdding] = useState(false);

  // One query goes out per pause in typing, not one per keystroke.
  useEffect(() => {
    const timer = setTimeout(() => {
      if (typed.trim() !== q) setParams((p) => { if (typed.trim()) p.set("q", typed.trim()); else p.delete("q"); return p; }, { replace: true });
    }, 250);
    return () => clearTimeout(timer);
  }, [typed, q, setParams]);
  const setSpace = (value: string) =>
    setParams((p) => { if (value) p.set("space", value); else p.delete("space"); return p; }, { replace: true });

  const spaceList = useResource<SpaceRow[]>(() => api<SpaceRow[]>("/spaces"), []);
  const spaces = useMemo(() => Object.fromEntries((Array.isArray(spaceList.data) ? spaceList.data : []).map((s) => [s.name, s.title])), [spaceList.data]);
  const named = Array.isArray(spaceList.data) ? spaceList.data : [];

  const pinned = useTier(TIERS[0].view, q, space, version);
  const about = useTier(TIERS[1].view, q, space, version);
  const people = useTier(TIERS[2].view, q, space, version);
  const areas = useTier(TIERS[3].view, q, space, version);
  const recent = useTier(TIERS[4].view, q, space, version);
  const tiers = [pinned, about, people, areas, recent];

  const { acts, sheets } = useClaimActs(say, changed);

  const loading = tiers.some((t) => t.loading);
  const failed = tiers.find((t) => t.error && !t.rows.length);
  const empty = !loading && !failed && tiers.every((t) => !t.rows.length);
  const narrowed = Boolean(q || space);

  return (
    <div>
      <Hero />
      <div className="mb-5 flex flex-wrap items-center gap-3">
        <label className="relative min-w-52 max-w-sm flex-1">
          <span className="sr-only">{STORED.search}</span>
          <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-fg-dimmer"><Icon name="search" size={14} /></span>
          <input type="search" value={typed} onChange={(e) => setTyped(e.target.value)} placeholder={STORED.search}
            className="h-10 w-full rounded-sm border border-line-ctl bg-surface pl-9 pr-3 text-ui text-fg placeholder:text-fg-dimmer focus:border-brand max-nav:h-11" />
        </label>
        {named.length ? (
          <label className="flex items-center">
            <span className="sr-only">{STORED.scope}</span>
            <select value={space} onChange={(e) => setSpace(e.target.value)}
              className="h-10 cursor-pointer rounded-sm border border-line-ctl bg-surface px-3 text-ui text-fg max-nav:h-11">
              <option value="">{STORED.allSpaces}</option>
              {named.map((s) => <option key={s.name} value={s.name}>{s.title}</option>)}
              <option value="none">{STORED.noSpace}</option>
            </select>
          </label>
        ) : null}
        <span className="ml-auto flex flex-wrap items-center justify-end gap-x-3 gap-y-1">
          <span className="text-meta text-fg-dimmer max-nav:order-last">{STORED.addWhat}</span>
          <Button line onClick={() => setAdding(true)}><span className="inline-flex items-center gap-1.5"><Icon name="plus" size={14} />{STORED.add}</span></Button>
        </span>
      </div>

      {loading && !tiers.some((t) => t.rows.length) ? <Skeleton lines={4} shape="row" /> : null}
      {failed ? <Failed error={failed.error!} retry={failed.reload} read="your memory" /> : null}
      {empty && narrowed ? (
        <Quiet title={STORED.nothing}>
          <Button onClick={() => { setTyped(""); setParams({}, { replace: true }); }}>Clear the search</Button>
        </Quiet>
      ) : null}
      {empty && !narrowed ? (
        <Quiet title={STORED.first.title} hint={STORED.first.hint}>
          <Button primary onClick={() => setAdding(true)}>{STORED.add}</Button>
        </Quiet>
      ) : null}
      {TIERS.map((tier, i) => <TierPlate key={tier.id} tier={tier} data={tiers[i]!} acts={acts} spaces={spaces} />)}
      {/* A sealed area no fact is filed in has no tier to stand in (a removed space leaves one): it is drawn here, alone. */}
      {!tiers[3]!.rows.length && !tiers[3]!.loading ? <AreaSeals spaces={spaces} alone={TIERS[3].title} /> : null}

      {!empty ? (
        <p className="mt-5 flex flex-wrap items-center gap-x-2 gap-y-1 text-meta text-fg-dimmer">
          {LEGEND.map(([label, means]) => (
            <span key={label} className="inline-flex items-center gap-1.5"><LabelTag label={label} />{means}</span>
          ))}
        </p>
      ) : null}

      <Suspense fallback={null}>
        {adding ? (
          <AddFact onClose={() => setAdding(false)} onAdd={async (text) => {
            try {
              const done = await api<ClaimAnswer>("/memory/claims", { method: "POST", body: { text, target: { day: true } } });
              say({ text: done.trace_id ? SAID.added : SAID.already, trace: done.trace_id });
              changed();
              return null;
            } catch (e) { return refusal(e); }
          }} />
        ) : null}
      </Suspense>
      {sheets}
    </div>
  );
}

function TierPlate({ tier, data, acts, spaces }: {
  tier: Tier; data: ReturnType<typeof useTier>; acts: Acts; spaces: Record<string, string>;
}) {
  if (!data.rows.length) return null;
  return (
    <section aria-label={tier.title} className="mt-6 first:mt-0">
      <h2 className="m-0 mb-3 flex items-baseline gap-2 text-title font-semibold text-fg">
        {tier.title}
        {tier.hint ? <span className="text-ui font-normal text-fg-dimmer">{tier.hint}</span> : null}
      </h2>
      {tier.id === "areas" ? <AreaSeals spaces={spaces} /> : null}
      <Plate label={`${tier.title} facts`}>
        {data.rows.map((claim) => <ClaimRow key={claim.id} claim={claim} acts={acts} spaces={spaces} />)}
      </Plate>
      {data.failed ? <p role="alert" className="m-0 mt-2 text-ui text-stop">{data.failed}</p> : null}
      {data.next ? (
        <div className="mt-3"><Button busy={data.paging} onClick={() => void data.showMore()}>{STORED.showMore}</Button></div>
      ) : null}
    </section>
  );
}
