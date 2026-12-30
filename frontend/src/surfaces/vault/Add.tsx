/* Add a secret, as the prototype draws it: a Name, a Type, what it is For, and the Value. The Types are the two the vault has a consumer for: a token a plugin's room is
 * lent as a file, and a provider's API key that hostd attaches to inference calls. An account password and a sign-in have a door of their own (Settings, and Reconnect on
 * the list); a password or an SSH key to type here would have no room to read it, so they are not offered. For a token it names the plugin that names it (the Name
 * follows, since the plugin reads one exact name) or "another name" to type one; for an API key it is the provider, and the Name is its slug.
 *
 * `POST /vault {kind, name, secret}`. The value lives in this component until the answer, is never drawn back, and a refusal is shown with hostd's own reason while the
 * sheet stays open. */
import { useState } from "react";

import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { visible } from "../../kernel/lib/visible";
import { Field } from "../../kernel/ui/Field";
import { errorText, Said } from "../../kernel/ui/feedback";
import { Button } from "../../kernel/ui/kit";
import { Sheet } from "../../kernel/ui/Sheet";
import type { Providers } from "../models/parts";

type Kind = "secret" | "api_key";
/** A token a plugin names: the plugin's name and title and the exact name its room reads. */
export type Named = { plugin: string; title: string; secret: string };

const NOTE: Record<Kind, string> = {
  api_key: "Stored encrypted in the vault and added to model calls for you. It is never shown again here.",
  secret: "Stored encrypted; a connector's sandbox is lent it as a file, and only for the secret its spec declares. It is never shown again here.",
};
const OTHER = "";

export function Add({ named, onClose, onStored }: { named: Named[]; onClose: () => void; onStored: () => void }) {
  const catalog = useResource<Providers>(() => api<Providers>("/providers"), []);
  const [kind, setKind] = useState<Kind>("secret");
  const [name, setName] = useState("");
  const [forWhom, setForWhom] = useState(OTHER);
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<string | null>(null);
  const keyed = (catalog.data?.providers ?? []).filter((p) => p.needs_key);

  const pick = (next: Kind) => { setKind(next); setName(""); setForWhom(OTHER); setRefused(null); };
  /* Choosing who it is for fills the Name the plugin or the provider reads, so it is never typed wrong. */
  const choose = (value: string) => {
    setForWhom(value);
    setName(value === OTHER ? "" : kind === "api_key" ? value : value.slice(value.indexOf("|") + 1));
  };
  const store = () => {
    setBusy(true);
    setRefused(null);
    /* A token chosen "For" a plugin is kept for that plugin: hostd lends it to that plugin's room alone. "Another name" is kept for none until the plugin that declares it starts. */
    const plugin = kind === "secret" && forWhom !== OTHER ? forWhom.slice(0, forWhom.indexOf("|")) : undefined;
    api("/vault", { method: "POST", body: { kind, name, secret, ...(plugin ? { plugin } : {}) } })
      .then(() => { setSecret(""); onStored(); })
      .catch((e: unknown) => setRefused(errorText(e)))
      .finally(() => setBusy(false));
  };

  return (
    <Sheet title="Add a secret" place="center" onClose={onClose} description={NOTE[kind]}>
      <form data-spec="vault.add" className="flex flex-col gap-3 p-4" onSubmit={(e) => { e.preventDefault(); if (name.trim() && secret.trim() && !busy) store(); }}>
        <Field as="select" label="Type" value={kind} onChange={(e) => pick(e.target.value as Kind)}>
          <option value="secret">Token</option>
          <option value="api_key">API key</option>
        </Field>
        <Field as="select" label="For" value={forWhom} onChange={(e) => choose(e.target.value)}>
          <option value={OTHER}>{kind === "api_key" ? "Choose a provider" : "Another name"}</option>
          {kind === "api_key"
            ? keyed.map((p) => <option key={p.slug} value={p.slug}>{p.name || p.slug}</option>)
            : named.map((n) => <option key={`${n.plugin}|${n.secret}`} value={`${n.plugin}|${n.secret}`}>{visible(n.title)} · {visible(n.secret)}</option>)}
        </Field>
        <Field label="Name" mono value={name} placeholder="e.g. uptime-kuma-key" readOnly={kind === "api_key" || forWhom !== OTHER}
          hint={kind === "api_key" ? "the provider's own name" : forWhom !== OTHER ? "the name the connector's card gives the token" : "the name a connector's card gives the token"}
          onChange={(e) => setName(e.target.value)} />
        <Field label="Value" type="password" mono autoComplete="off" placeholder="Paste here" value={secret} onChange={(e) => setSecret(e.target.value)} />
        <Said text={kind === "api_key" && catalog.error ? errorText(catalog.error) : null} bad />
        <Said text={refused} bad />
        <div className="flex justify-end gap-2">
          <Button ghost size="xs" onClick={onClose}>Cancel</Button>
          <Button primary type="submit" busy={busy} disabled={!name.trim() || !secret.trim()} title="name it and paste the value first">Add</Button>
        </div>
      </form>
    </Sheet>
  );
}
