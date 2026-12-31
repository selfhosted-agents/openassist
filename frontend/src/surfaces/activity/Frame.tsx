/* The frame every History tab sits in: the head, the status line (is it working, what waits on you, what ran today, what was refused,
 * what it cost) and the tabs: the four logs, then what you allowed, what it cost and the nightly check. The status line's figures are the owner's local day; a read that failed draws no figure, and the
 * tabs' counts are the same. The tabs are links, so a tab is an address that reloads to itself. */
import type { ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { useRevision } from "../../kernel/lib/stream";
import { answered, useResource } from "../../kernel/lib/useResource";
import { clock } from "../../kernel/ui/clock";
import { Page } from "../../kernel/ui/kit";
import { ServiceBanner } from "../../kernel/ui/ServiceBanner";
import { Shown } from "../../kernel/ui/Shown";
import { SubNav, type SubNavItem } from "../../kernel/ui/SubNav";
import { whatOf, useStatus } from "./status";
import type { AnalystRead, Grant } from "./types";
import { count, HEAD, inLog, inRuns, spentWord, STATUS, TABS } from "./words";

function Figure({ n, label, hint }: { n: string | null; label: string; hint?: string }) {
  return n === null ? null : <span title={hint}><b className="font-semibold text-fg tnum">{n}</b> {label}</span>;
}

function StatusLine() {
  const s = useStatus();
  const working = s.running && s.running.length > 0 ? s.running : null;
  const chat = working?.[0]?.conversation_id;
  return (
    <section role="status" aria-label="status" className="card mb-5 flex flex-wrap items-center gap-x-3.5 gap-y-2 px-4 py-3.5">
      <div className="flex min-w-[14rem] flex-1 items-center gap-2.5">
        <span aria-hidden className={`size-2.5 shrink-0 rounded-full ${working ? "bg-brand" : "bg-fg-dimmer"}`} />
        <div className="min-w-0 text-ui font-semibold text-fg">
          <Shown text={working ? STATUS.working(whatOf(working[0]!)) : s.running === null ? "" : STATUS.idle} />
          <small className="block text-body font-normal text-fg-dim">
            {working ? STATUS.running(working.length)
              : s.last ? <Shown text={STATUS.last(whatOf(s.last), s.last.started_ts ? clock(s.last.started_ts) : "")} />
              : s.running === null ? "" : STATUS.nothing}
            {working && chat ? <> · <More to={`/chat/${encodeURIComponent(chat)}/watch`}>{STATUS.watch}</More></> : null}
          </small>
        </div>
      </div>
      <p className="m-0 flex flex-wrap gap-x-4.5 gap-y-1 text-body text-fg-dim">
        <Figure n={s.waiting === null ? null : count(s.waiting)} label={STATUS.waiting} />
        <Figure n={s.calls === null ? null : `${count(s.calls)}${s.callsMore ? "+" : ""}`} label={s.calls === 1 && !s.callsMore ? STATUS.call : STATUS.calls} hint={STATUS.callsHint} />
        <Figure n={s.refused === null ? null : `${count(s.refused)}${s.refusedMore ? "+" : ""}`} label={STATUS.refused} />
        <Figure n={s.spent === null ? null : spentWord(s.spent)} label={STATUS.spent} />
      </p>
    </section>
  );
}

/** The two tabs that carry a count: how many permissions are in force, and how many findings call for a look. */
function useTabs(): SubNavItem[] {
  const { pathname } = useLocation();
  const approvalsRev = useRevision("approvals");
  const eventsRev = useRevision("events");
  const grants = useResource<{ grants: Grant[] }>(() => api("/approvals/grants"), [approvalsRev]);
  const analyst = useResource<AnalystRead>(() => api<AnalystRead>("/analyst/findings"), [eventsRev]);
  const standing = answered(grants)?.grants;
  const filed = answered(analyst)?.findings;
  const held = Array.isArray(standing) ? standing.length : 0;
  const found = (Array.isArray(filed) ? filed : []).filter((f) => f.source === "A" && f.tier !== "note").length;
  return TABS.map((tab) => ({
    id: tab.id, label: tab.label, to: tab.to,
    match: tab.id === "log" ? () => inLog(pathname) : tab.id === "runs" ? () => inRuns(pathname) : undefined,
    badge: tab.id === "permissions" ? held : tab.id === "analyst" ? found : undefined,
    tone: tab.id === "analyst" ? "signal" as const : undefined,
  }));
}

export function Frame({ children }: { children: ReactNode }) {
  const tabs = useTabs();
  return (
    <Page title={HEAD.title} subtitle={HEAD.sub} tabs={false}>
      <ServiceBanner />
      <StatusLine />
      <SubNav items={tabs} label="activity" />
      {children}
    </Page>
  );
}

/** A link a tab's body gives to another tab or page. */
export const More = ({ to, children }: { to: string; children: ReactNode }) => (
  <Link to={to} className="text-body font-medium text-brand no-underline hover:underline">{children}</Link>
);
