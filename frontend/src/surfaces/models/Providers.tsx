/* providers — every provider the catalog offers (`GET /providers`): the presets (FreeLLMAPI, Ollama, Anthropic, OpenAI) and the custom endpoint, each a row
 * that says whether it is connected (the provider accepted its key) and what its own listing says it can run (`GET /providers/{slug}/models`, asked through hostd where the key is). Edit
 * and Set up open the provider's sheet (`ProviderSheet`): the key goes to the vault at once and a new host files an approval, and that card is drawn
 * on the row of the provider it would admit, because it belongs to no turn. Two rows can each carry a Fetch again and an Edit, so each control's accessible name says which provider it acts on. */
import { useEffect, useState } from "react";

import { api } from "../../kernel/lib/api";
import { hostOf } from "../../kernel/lib/format";
import { useRevision } from "../../kernel/lib/stream";
import { useResource, type Resource } from "../../kernel/lib/useResource";
import { Button, Pill } from "../../kernel/ui/kit";
import { Icon } from "../../kernel/ui/Icon";
import { Shown } from "../../kernel/ui/Shown";
import { Loaded } from "../../kernel/ui/State";
import { ApprovalCard } from "../../kernel/shell/ApprovalCard";
import { isHostCard } from "../../kernel/shell/cardWords";
import type { Approval } from "../../kernel/lib/approvaltypes";
import { Said, saidOf } from "../../kernel/ui/feedback";
import { hostRefused, isHeld, kindWord, listingWords, providerWord, proxyRefused, standing, type Listing, type Provider, type Providers as Catalog } from "./parts";
import { ProviderSheet, type ChainLever } from "./ProviderSheet";

export function Providers({ providers, chain, onChain, onChanged, onListed }: {
  providers: Resource<Catalog>;
  /** The chat chain as it stands, and the way to write it: a preset's sheet offers to put its own fallback first. */
  chain?: ChainLever;
  onChain: (value: string[]) => Promise<void>;
  /** The roles' choices move when a provider is added or forgotten, and when a listing is read. */
  onChanged: () => void;
  onListed: () => void;
}) {
  const approvalsRev = useRevision("approvals");
  const pending = useResource<Approval[]>(() => api<Approval[]>("/approvals"), [approvalsRev]);
  const [said, setSaid] = useState<string | null>(null);
  const changed = (note?: string) => { providers.reload(); onChanged(); pending.reload(); setSaid(note ?? null); };
  /* A host card belongs to no turn, so it has no thread to be drawn in: it is drawn on the row of the
     provider it would admit (`provider-endpoint:<slug>`), with the exact host on it. */
  const hostCards = (pending.data || []).filter(isHostCard);
  const slugOf = (card: Approval) => String(card.trace_id ?? "").replace(/^provider-endpoint:/, "");
  /* The slugs whose host card is waiting for a tap; null until the cards are read. */
  const waiting = pending.data ? new Set(hostCards.map(slugOf)) : null;
  return (
    <Loaded resource={providers} skeleton={2} skeletonShape="row">
      {(d) => (
        <div className="flex flex-col gap-3">
          {(d.providers || []).length ? (
            <ul aria-label="providers" className="m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest">
              {/* The key carries the provider's own state, so a host the owner just approved lists again. */}
              {(d.providers || []).map((p) => (
                <ProviderRow key={`${p.slug}:${p.state}:${p.endpoint_source}`} row={p} waits={waiting ? waiting.has(p.slug) : null}
                  cards={hostCards.filter((card) => slugOf(card) === p.slug)} known={(d.providers || []).find((q) => q.slug === p.known_as)}
                  chain={chain} onChain={onChain} onChanged={changed} onListed={onListed} onAuth={providers.reload} />
              ))}
            </ul>
          ) : <p className="m-0 text-body text-fg-dim">The catalog lists no provider.</p>}
          {/* A card for a provider the catalog no longer lists has no row to sit on. */}
          {hostCards.filter((card) => !(d.providers || []).some((p) => p.slug === slugOf(card))).map((card) => <ApprovalCard key={card.id} row={card} onDecided={() => changed()} />)}
          <Said text={said} />
        </div>
      )}
    </Loaded>
  );
}

function ProviderRow({ row, waits, cards, known, chain, onChain, onChanged, onListed, onAuth }: {
  row: Provider; waits: boolean | null; cards: Approval[]; known?: Provider; chain?: ChainLever; onChain: (value: string[]) => Promise<void>;
  onChanged: (note?: string) => void; onListed: () => void;
  /** The listing is a probe of the key and the server records what it said: read the catalog again so the pill agrees. */
  onAuth: () => void;
}) {
  const held = isHeld(row);
  const listing = useResource<Listing | null>(
    () => (held ? api<Listing>(`/providers/${encodeURIComponent(row.slug)}/models`) : Promise.resolve(null)), [row.slug, held]);
  const [open, setOpen] = useState(false);
  const [allowing, setAllowing] = useState(false);
  const [allowSaid, setAllowSaid] = useState<string | null>(null);
  useEffect(() => { if (listing.data) onListed(); }, [listing.data, onListed]);
  useEffect(() => {
    if (listing.loading || !held) return;
    const refused = row.last_auth === "refused";
    if (listing.error ? !refused : refused) onAuth();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [listing.loading]);
  /* THE VAULT'S PROXY REFUSED THE ADDRESS THE OWNER APPROVED: Allow saves it again with the password, which the vault checks itself, and the proxy
     then carries that one host. Only an approved address: a shipped one is on the proxy's own list, and saving it again would change nothing. */
  const refusedAt = held && row.endpoint_source === "approved" && row.base_url ? proxyRefused(listing.error) : null;
  const allow = () => {
    setAllowing(true);
    setAllowSaid(null);
    api<{ note?: string }>(`/providers/${encodeURIComponent(row.slug)}/enrol`, { method: "POST", body: { base_url: row.base_url, free: Boolean(row.granted?.free) } })
      .then((r) => { onChanged(r.note); listing.reload(); })
      .catch((e: unknown) => setAllowSaid(saidOf(e)))
      .finally(() => setAllowing(false));
  };
  /* A refetch that failed leaves the last listing in `data`: it is not shown as if it were current. */
  const ids = listing.error ? [] : (listing.data?.models || []).map((m) => m.id);
  /* A Custom row that is really a preset (FreeLLMAPI's own host and port) says which. */
  const word = known ? `${providerWord(known)} (set up as a custom endpoint)` : providerWord(row);
  /* A provider that holds nothing yet but whose host card waits is not "Not set up": it is waiting on that card. */
  const waiting = !held && waits === true;
  const detail = held
    ? [hostOf(row.base_url), row.has_key && !row.on_machine ? "key in the Vault" : null, ids.length ? `${ids.length} model${ids.length === 1 ? "" : "s"}` : null].filter(Boolean).join(" · ")
    : waiting ? hostOf(row.base_url) || "Its host needs your tap" : row.endpoint_denied ? "Its address was not allowed" : "Not set up";
  /* CONNECTED ONLY AFTER IT ANSWERED: the listing is the page's question to the provider, and a provider that is stopped (Ollama) has a key and an approved host all the same. */
  const state = held || waiting ? standing(row, waits, !held ? undefined : hostRefused(listing.error) ? "refused-host" : listing.error ? "silent" : listing.first ? "checking" : undefined) : null;
  return (
    <li className="border-t border-line px-4 py-3 first:border-t-0">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <span aria-hidden="true" className="grid size-9 shrink-0 place-items-center rounded-m bg-surface-3 text-fg-dim">
          <Icon name={row.on_machine ? "home" : "globe"} size={18} />
        </span>
        <div className="min-w-[11rem] flex-1">
          <p className="m-0 flex flex-wrap items-center gap-2 text-ui font-medium text-fg">
            {word}<Pill outline>{kindWord(row)}</Pill>
          </p>
          <p className="m-0 text-body text-fg-dim [overflow-wrap:anywhere]" title={row.base_url || undefined}>{detail}</p>
        </div>
        {state ? (
          <span className={state.tone === "here" ? "max-nav:hidden" : undefined}>
            <Pill tone={state.tone}>{state.tone === "here" ? <Icon name="check" size={12} /> : null}{state.word}</Pill>
          </span>
        ) : null}
        {held && (listing.error || (listing.data && !ids.length)) ? (
          <Button size="xs" label={`Fetch again for ${row.slug}`} busy={listing.loading && !listing.first} onClick={listing.reload}>Fetch again</Button>
        ) : null}
        <Button size="xs" ghost={held} label={`${held ? "Edit" : "Set up"} ${word}`} onClick={() => setOpen(true)}>{held ? "Edit" : "Set up"}</Button>
      </div>
      {known ? <p className="m-0 mt-1 text-meta text-fg-dim">This is {providerWord(known)}. Set up the {providerWord(known)} row with the same key, then forget this one, to use its own fallback.</p> : null}
      {held && listing.error ? (waits === true
        ? <p role="status" className="m-0 mt-1 text-meta text-fg-dim">{listingWords(listing.error, true)}</p>
        : <p role="alert" className="m-0 mt-1 text-meta text-stop [overflow-wrap:anywhere]"><Shown text={listingWords(listing.error, false, row.endpoint_denied)} /></p>) : null}
      {refusedAt ? (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <Button size="xs" busy={allowing} label={`Allow ${refusedAt.host} for ${row.slug}`} onClick={allow}>Allow {refusedAt.host}:{refusedAt.port}</Button>
          <span className="text-meta text-fg-dim">{row.proxy_listed
            ? "The vault's proxy carries it now; it takes it up in a few seconds. Fetch again if it still says refused."
            : "Lets the vault's proxy carry this one host for this provider. Your password is asked."}</span>
        </div>
      ) : null}
      {allowSaid ? <p role="alert" className="m-0 mt-1 text-meta text-stop">{allowSaid}</p> : null}
      {held && !listing.error && listing.data && !ids.length ? <p className="m-0 mt-1 text-meta text-fg-dim">This provider lists no models.</p> : null}
      {cards.map((card) => <div key={card.id} className="mt-3"><ApprovalCard row={card} onDecided={() => onChanged()} /></div>)}
      {open ? (
        <ProviderSheet row={row} word={word} listing={listing} ids={ids} chain={chain} onChain={onChain} onClose={() => setOpen(false)}
          onDone={(note) => { setOpen(false); onChanged(note); }} />
      ) : null}
    </li>
  );
}
