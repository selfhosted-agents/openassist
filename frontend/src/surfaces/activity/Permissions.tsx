/* Activity's Permissions tab: everything the owner has allowed, in one place, with a way to take any of it back. The standing grants are the
 * gateway's (`GET /approvals/grants`: a call allowed for a task, until the task ends or the grant runs out; a private mark allowed in a chat, until Start clean) and Revoke is the one act here,
 * a route that can only take away. A model address the owner allowed (`GET /providers`, `endpoint_source: approved`) is listed beside them: it stays allowed until it is revoked, and its Revoke
 * is the Models page's Forget (`DELETE /providers/{slug}`), which drops the key with it, so it asks first. What was allowed ONCE is not listed: it is spent and cannot be revoked, so a row that says Used is a row that
 * cannot be acted on (Activity's log has it). The per-tool switches and the ask levers are each a page of their own, one tap on. */
import { useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { hostOf } from "../../kernel/lib/format";
import { useRevision } from "../../kernel/lib/stream";
import { answered, useResource } from "../../kernel/lib/useResource";
import { providerWord } from "../../kernel/lib/words";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Button, Pill } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { Failed, Skeleton } from "../../kernel/ui/State";
import type { Provider } from "../models/parts";
import type { Grant } from "./types";
import { PERMS, untilWords } from "./words";

/** A private mark allowed in a chat (`scope: "chat"`) covers that chat until Start clean, for at most seven days: the row says so instead of "for this task". */
function GrantRow({ grant, revoke, busy }: { grant: Grant; revoke: () => void; busy: boolean }) {
  const chat = grant.scope === "chat";
  return (
    <li className="flex flex-wrap items-center gap-3 border-t border-line px-4 py-3 first:border-t-0" data-testid="grant">
      <span className="w-24 shrink-0"><Pill tone="signal">{chat ? PERMS.forChat : PERMS.forTask}</Pill></span>
      <div className="min-w-0 flex-1">
        <p className="m-0 text-ui text-fg [overflow-wrap:anywhere]"><Shown text={grant.what} /></p>
        <p className="m-0 text-body text-fg-dim [overflow-wrap:anywhere]">
          {[grant.given_by, chat ? PERMS.chatEnds : untilWords(grant.until)].filter(Boolean).map((part, i) => <span key={i}>{i ? " · " : ""}<Shown text={String(part)} /></span>)}
        </p>
      </div>
      <Button size="xs" busy={busy} onClick={revoke} label={`${PERMS.revoke} ${grant.what}`}>{PERMS.revoke}</Button>
    </li>
  );
}

/** A model address the owner allowed: the provider and the host its questions go to. Revoking it forgets the provider's key and address, so it asks first. */
function EndpointRow({ row, revoke, busy }: { row: Provider; revoke: () => void; busy: boolean }) {
  const [asking, setAsking] = useState(false);
  const what = PERMS.endpoint(providerWord(row), hostOf(row.base_url));
  return (
    <li className="flex flex-wrap items-center gap-3 border-t border-line px-4 py-3 first:border-t-0" data-testid="endpoint-grant">
      <span className="w-24 shrink-0"><Pill tone="signal">{PERMS.endpointTag}</Pill></span>
      <div className="min-w-0 flex-1">
        <p className="m-0 text-ui text-fg [overflow-wrap:anywhere]"><Shown text={what} /></p>
        <p className="m-0 text-body text-fg-dim">{asking ? PERMS.endpointDrops : PERMS.endpointEnds}</p>
      </div>
      {asking ? (
        <>
          <Button size="xs" tone="stop" busy={busy} onClick={revoke} label={`${PERMS.revoke} ${what}`}>{PERMS.revoke}</Button>
          <Button size="xs" ghost disabled={busy} title="it is being revoked" onClick={() => setAsking(false)} label={`Keep ${what}`}>Keep</Button>
        </>
      ) : <Button size="xs" onClick={() => setAsking(true)} label={`${PERMS.revoke} ${what}`}>{PERMS.revoke}</Button>}
    </li>
  );
}

export default function Permissions() {
  const approvalsRev = useRevision("approvals");
  const grants = useResource<{ grants: Grant[] }>(() => api("/approvals/grants"), [approvalsRev]);
  const providers = useResource<{ providers?: Provider[] }>(() => api("/providers"), [approvalsRev]);
  const [busy, setBusy] = useState<string | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const revoke = (path: string, method: "POST" | "DELETE", reload: () => void) => {
    setBusy(path);
    setSaid(null);
    api(path, { method })
      .then(reload)
      .catch((e: unknown) => setSaid(`${PERMS.notRevoked}: ${errorText(e)}`))
      .finally(() => setBusy(null));
  };
  const standing = answered(grants)?.grants ?? [];
  const endpoints = (answered(providers)?.providers ?? []).filter((p) => p.endpoint_source === "approved" && p.base_url);
  const waiting = grants.data === null && grants.error === null;
  return (
    <div className="flex flex-col gap-4">
      <p className="m-0 text-ui text-fg-dim">{PERMS.intro}</p>
      {waiting ? <Skeleton lines={3} shape="row" /> : (
        <>
          {/* NOTHING IS ALLOWED is said only once both reads have answered: a read still loading or failed may hold what is. */}
          {standing.length === 0 && endpoints.length === 0 && answered(grants) !== null && answered(providers) !== null
            ? <p className="m-0 card px-4 py-6 text-center text-body text-fg-dim">{PERMS.none}</p> : null}
          {standing.length > 0 || endpoints.length > 0 ? (
            <ul aria-label={PERMS.title} className="m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest">
              {standing.map((g) => {
                const path = `/approvals/grants/${encodeURIComponent(g.id)}/revoke`;
                return <GrantRow key={g.id} grant={g} busy={busy === path} revoke={() => revoke(path, "POST", grants.reload)} />;
              })}
              {endpoints.map((p) => {
                const path = `/providers/${encodeURIComponent(p.slug)}`;
                return <EndpointRow key={p.slug} row={p} busy={busy === path} revoke={() => revoke(path, "DELETE", providers.reload)} />;
              })}
            </ul>
          ) : null}
        </>
      )}
      <Said text={said} bad />
      {grants.error ? <Failed error={grants.error} retry={grants.reload} read={PERMS.reads.grants} /> : null}
      {providers.error ? <Failed error={providers.error} retry={providers.reload} read={PERMS.reads.endpoints} /> : null}
      <div className="mt-2 grid grid-cols-2 gap-4 max-nav:grid-cols-1">
        {PERMS.cards.map((card) => (
          <Link key={card.to} to={card.to} className="card card-pad block text-inherit no-underline hover:bg-surface-2">
            <b className="text-ui text-fg">{card.title}</b>
            <p className="m-0 mt-1 text-body text-fg-dim">{card.body}</p>
          </Link>
        ))}
      </div>
    </div>
  );
}
