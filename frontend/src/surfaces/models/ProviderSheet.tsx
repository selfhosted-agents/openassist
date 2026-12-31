/* One provider's sheet, from its row's Edit or Set up. The form follows the catalog's own flags: a base URL for a custom endpoint (a new host is an
 * approval card, never a silent allow; a preset suggests the URL a container reaches the owner's computer at), an API key where the provider needs one
 * (`POST /providers/{slug}/enrol` files it in the vault at once and it is never shown again), and for a custom endpoint whether it costs nothing per call.
 * A model daemon on your machine or network (Ollama) shows its address and may be moved to another, through the same enrol and approval card.
 * A held provider also lists the models its endpoint says it can run, each with a window the owner may write: the numbers are staged here and the form's one Save writes them first (`POST /providers/{slug}/window`),
 * then the key and the address. It offers to put its own fallback model first in the chat chain when the catalog names one,
 * and Forget names what it drops before it drops it (`DELETE /providers/{slug}`: the key and the approved host together). */
import { useState } from "react";

import { api } from "../../kernel/lib/api";
import type { Resource } from "../../kernel/lib/useResource";
import { Field } from "../../kernel/ui/Field";
import { Said, saidOf } from "../../kernel/ui/feedback";
import { Button } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { Sheet } from "../../kernel/ui/Sheet";
import { Skeleton } from "../../kernel/ui/State";
import { ModelWindow } from "./ModelWindow";
import { isHeld, type Listing, type Provider } from "./parts";

/** The chat chain as the Models page read it: its members in order and how many it may hold. */
export type ChainLever = { value: unknown; maximum: number | null };

export function ProviderSheet({ row, word, listing, ids, chain, onChain, onClose, onDone }: {
  row: Provider; word: string; listing: Resource<Listing | null>; ids: string[]; chain?: ChainLever;
  onChain: (value: string[]) => Promise<void>; onClose: () => void; onDone: (note: string) => void;
}) {
  const held = isHeld(row);
  const custom = row.group === "custom";
  /* A model daemon on your machine or network (Ollama) ships with an address and may be moved: a changed one goes through the same enrol, and so the same approval card,
     as a custom endpoint's. Only a changed address is sent, so saving the shipped one files no card. */
  const local = row.group === "local";
  /* The models that say their window: a listing that failed shows none, as `ids` does not either. */
  const windows = listing.error ? [] : (listing.data?.models || []).flatMap((m) => (m.window ? [{ id: m.id, window: m.window }] : []));
  /* The preset's own fallback model (FreeLLMAPI's `auto`), offered first in the chain once its host is approved and its listing names it (the chain only takes listed models), unless it already leads or the chain is full. */
  const members = Array.isArray(chain?.value) ? (chain.value as string[]) : [];
  const head = row.suggest_chain_head ? `${row.slug}/${row.suggest_chain_head}` : null;
  const offered = Boolean(head && chain && row.endpoint_source === "approved" && ids.includes(row.suggest_chain_head!) && members[0] !== head
    && (members.includes(head!) || chain.maximum == null || members.length < chain.maximum));
  const [url, setUrl] = useState(row.base_url ?? "");
  const moved = local && url.trim() !== "" && url.trim() !== (row.base_url ?? "").trim();
  const [key, setKey] = useState("");
  /* A subscription bridge is the owner's own flat-rate subscription: no price per call, so its form starts with Free ticked until an address was granted without it. */
  const [free, setFree] = useState(row.granted ? Boolean(row.granted.free) : row.slug === "bridge");
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  /* THE WINDOWS TO WRITE with Save: a model's number, or null to take the owner's back. A model with no entry has nothing to write. */
  const [staged, setStaged] = useState<Record<string, number | null>>({});
  const stage = (model: string, tokens: number | null | undefined) => setStaged((was) => {
    const { [model]: _gone, ...rest } = was;
    return tokens === undefined ? rest : { ...rest, [model]: tokens };
  });
  const writes = Object.entries(staged);
  const forgettable = row.endpoint_source === "approved" || Boolean(row.needs_key && row.has_key);

  /* ONE SAVE: the windows first (a number the endpoint refuses stops here, with the others left staged), then the key and the address. */
  const save = async () => {
    setBusy(true);
    setSaid(null);
    try {
      for (const [model, tokens] of writes) {
        await api(`/providers/${encodeURIComponent(row.slug)}/window`, { method: "POST", body: { model, tokens } });
        stage(model, undefined);
      }
      if (writes.length) listing.reload();
      /* Windows alone are not a change to the key or the address: a held endpoint's own URL is already in the box, and sending it again would be no change. */
      if (writes.length && !key.trim() && !(custom && url.trim() !== (row.base_url ?? "").trim()) && !moved) { onDone("Window saved."); return; }
      const body: Record<string, unknown> = {};
      if (custom && url.trim()) { body.base_url = url.trim(); body.free = free; }
      /* A MOVED DAEMON KEEPS COSTING NOTHING: off this machine it is no longer free by where it runs (`on_machine_here`), so the card carries the declaration for the owner to
         approve; without it every call to a model no pricebook prices is refused once the move is approved (`tests/api/test_providers_api.py`, moving Ollama). */
      if (moved) { body.base_url = url.trim(); body.free = true; }
      if (key.trim()) body.key = key.trim();
      const r = await api<{ note?: string; key_stored?: boolean }>(`/providers/${encodeURIComponent(row.slug)}/enrol`, { method: "POST", body });
      setKey("");
      onDone([writes.length ? "Window saved." : null, r.key_stored ? "Key stored in the Vault." : null, r.note].filter(Boolean).join(" ") || `${word} stored.`);
    } catch (e: unknown) {
      setSaid(saidOf(e));
    } finally {
      setBusy(false);
    }
  };
  const putFirst = () => {
    setBusy(true);
    setSaid(null);
    /* IN PLACE OF THE FIRST MODEL, never pushing it behind as a fallback nobody chose; the backups after it stay. */
    onChain([head!, ...members.slice(1).filter((m) => m !== head)])
      .then(() => onDone(`${row.suggest_chain_head} is now your main chat model.`))
      .catch((e: unknown) => setSaid(saidOf(e)))
      .finally(() => setBusy(false));
  };
  const forget = () => {
    setBusy(true);
    setSaid(null);
    api(`/providers/${encodeURIComponent(row.slug)}`, { method: "DELETE" })
      .then(() => onDone(`Forgot ${word}.`))
      .catch((e: unknown) => { setSaid(saidOf(e)); setAsking(false); })
      .finally(() => setBusy(false));
  };

  return (
    <Sheet title={word} place="center" onClose={onClose}
      description={row.on_machine ? "Runs on your network. Nothing leaves." : "A cloud provider. Your prompts leave this machine."}>
      <form className="flex flex-col gap-3 p-4" onSubmit={(e) => { e.preventDefault(); if (!busy && ((custom && url.trim()) || moved || key.trim() || writes.length)) void save(); }}>
        {local ? (
          <Field label="Address" mono value={url} placeholder="http://host.docker.internal:11434/v1"
            hint="Where it answers. To use one on another computer, type its address, for example http://ollama.lan:11434/v1. A new address asks for your OK first, and stays free of charge."
            onChange={(e) => setUrl(e.target.value)} />
        ) : null}
        {custom ? (
          <Field label="base URL" mono value={url} placeholder={row.suggest_base_url || "https://…/v1"}
            hint="A server on this machine is reached as host.docker.internal, not localhost. If it only answers to localhost, give it an API key and paste that key here."
            onChange={(e) => setUrl(e.target.value)} />
        ) : null}
        {row.needs_key ? (
          <Field label="API key" type="password" mono autoComplete="off" value={key}
            placeholder={row.has_key ? "a key is stored — type one to replace it" : ""}
            hint="goes to the vault; not shown again" onChange={(e) => setKey(e.target.value)} />
        ) : null}
        {custom ? (
          <label className="flex items-center gap-2 text-meta text-fg-dim">
            <input type="checkbox" checked={free} onChange={(e) => setFree(e.target.checked)} />
            free — it costs nothing per call
          </label>
        ) : null}
        {held ? (
          <div>
            <h3 className="m-0 mb-1 text-ui font-semibold text-fg">Models it lists</h3>
            {listing.first && listing.loading ? <Skeleton lines={3} shape="row" /> : ids.length ? (
              windows.length ? (
                /* An endpoint that is not on this machine: each model says which window its turns are held to, and the owner may write one. */
                <ul aria-label="models and their windows" className="m-0 flex max-h-64 list-none flex-col gap-1.5 overflow-y-auto p-0">
                  {windows.map(({ id, window }) => <ModelWindow key={id} id={id} facts={window} staged={staged[id]} onStage={(tokens) => stage(id, tokens)} />)}
                </ul>
              ) : (
                <ul className="m-0 flex max-h-48 list-none flex-wrap gap-x-3 gap-y-0.5 overflow-y-auto break-all p-0 font-mono text-meta text-fg-dim">
                  {ids.map((id) => <li key={id}><Shown text={id} /></li>)}
                </ul>
              )
            ) : <p className="m-0 text-meta text-fg-dim">None read yet.</p>}
          </div>
        ) : null}
        {offered ? (
          <div className="flex flex-wrap items-center gap-2">
            <Button size="xs" busy={busy} label={`Use ${word} ${row.suggest_chain_head} as the first model`} onClick={putFirst}>
              Use {word} {row.suggest_chain_head} as the first model
            </Button>
            <span className="text-meta text-fg-dim">It picks a model that works, so your chain falls further only when {word} is down.</span>
          </div>
        ) : null}
        <Said text={said} bad plain />
        {asking ? (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-meta text-fg-dim">Drops its key and its approved host.</span>
            <Button tone="stop" label={`Forget ${row.slug}`} busy={busy} onClick={forget}>Forget</Button>
            <Button label={`Keep ${row.slug}`} disabled={busy} title="it is being forgotten" onClick={() => setAsking(false)}>Keep</Button>
          </div>
        ) : (
          <div className="flex flex-wrap items-center justify-end gap-2">
            {held && forgettable ? (
              <span className="mr-auto"><Button tone="stop" label={`Forget ${row.slug}`} title="drops its key and its approved host" onClick={() => setAsking(true)}>Forget</Button></span>
            ) : null}
            <Button ghost size="xs" onClick={onClose}>Cancel</Button>
            <Button primary type="submit" busy={busy} disabled={!(custom && url.trim()) && !moved && !key.trim() && !writes.length}
              title={custom ? "give it a key, or a base URL" : row.needs_key ? "type its key first" : local ? "change its address first" : "there is nothing to change here"}>{held ? "Save" : "Connect"}</Button>
          </div>
        )}
      </form>
    </Sheet>
  );
}
