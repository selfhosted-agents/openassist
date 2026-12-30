/* Settings › Security (`settings.security`): who is signed in and the password, the push topic, the
 * connected accounts and the Vault's door. The agents roster is Advanced's own page (`advanced/AgentsPage`).
 *
 * PUSH is the `ntfy.topic` lever, saved through `PUT /settings`; the jobs read it, and the host is
 * the policy file's, so the row never names one. "Send a test" is `POST /settings/ntfy/test`: the
 * declared `ntfy-test` job posts one fixed line, and its answer is the sentinel's, sent or refused.
 * What posts there is the chain check on a break and the analyst's criticals, nothing else. An emptied topic saved is push turned off (the store takes "" for this one lever).
 * CHANNELS (Telegram, Signal) have no backend, so nothing here draws them.
 */
import { useState } from "react";

import { api } from "../../kernel/lib/api";
import { openConsent } from "../../kernel/lib/consent";
import { useResource } from "../../kernel/lib/useResource";
import type { Account } from "../../contract/wire";
import { Button } from "../../kernel/ui/kit";
import { Field } from "../../kernel/ui/Field";
import { Said, errorText } from "../../kernel/ui/feedback";

import { SignOutItem } from "./You";
import { Group, Item, Label, type ConnectStatus, type Connector, type Save, type Setting } from "./parts";

const TOPIC_KEY = "ntfy.topic";
type Tested = { sent: boolean; detail: string };

export default function Security({ byKey, save }: { byKey: Map<string, Setting>; save: Save }) {
  const topic = byKey.get(TOPIC_KEY);
  return (
    <>
      <Group label="account">
        <AccountItem />
        <PasswordItem />
        <SignOutItem />
        {topic ? <PushItem row={topic} save={save} /> : null}
      </Group>
      <Connects />
      <div className="mt-5">
        <Group label="vault">
          <Item title="Vault" desc="every secret it holds, and the access log">
            <Button to="/vault">Open the Vault</Button>
          </Item>
        </Group>
      </div>
    </>
  );
}

/* The username is read-only here: it is the identity the sign-in page created, and renaming it is not in
   the account contract. What the row says, plainly, is what the contract does NOT have: no email, no
   display name. */
function AccountItem() {
  const account = useResource<Account>(() => api("/account"), []);
  return (
    <Item title={account.error ? "Account" : <>Signed in as <b className="font-mono">{account.data ? account.data.username || "—" : "…"}</b></>}
      desc="You — the one account on this machine. No email or profile is kept."
      below={<Said text={account.error} bad />}>
      {account.error ? <Button onClick={account.reload}>Try again</Button> : null}
    </Item>
  );
}

function PushItem({ row, save }: { row: Setting; save: Save }) {
  const saved = String(row.value ?? "");
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null);
  const value = draft ?? saved;
  /* An emptied box is a change too: saving it turns push off, so a saved topic is never stuck. */
  const changed = draft !== null && draft.trim() !== saved;
  const ready = !!saved && draft === null;
  const store = () => {
    setSaid(null);
    const topic = value.trim();
    save(row.key, topic)
      .then(() => { setDraft(null); setSaid({ text: topic ? "topic saved" : "push is off" }); })
      .catch((e: unknown) => setSaid({ text: errorText(e), bad: true }));
  };
  const test = () => {
    setBusy(true);
    setSaid(null);
    api<Tested>("/settings/ntfy/test", { method: "POST" })
      .then((got) => setSaid(got.sent ? { text: "test sent" } : { text: `not sent: ${got.detail}`, bad: true }))
      .catch((e: unknown) => setSaid({ text: errorText(e), bad: true }))
      .finally(() => setBusy(false));
  };
  return (
    <Item id="set-push" title="Phone alerts (ntfy)"
      desc="Alerts you when something looks wrong, through your own ntfy topic. An alert names what broke, never a note, mail or file. Empty the box and save to turn it off."
      below={<>
        <div className="mt-2 flex flex-wrap items-end gap-2">
          <Field label="ntfy topic" mono value={value} className="w-64"
            onChange={(e) => setDraft(e.target.value)} />
          <Button disabled={!changed} title={changed ? undefined : "Change the topic first"} onClick={store}>Save</Button>
          <Button busy={busy} disabled={!ready} title={ready ? undefined : "Save a topic first"} onClick={test}>Send a test</Button>
        </div>
        <Said text={said?.text ?? (saved ? null : "not set up")} bad={said?.bad} />
      </>} />
  );
}

/* A browser signed in by cookie must prove the current password (a copied session must not become a
   permanent one); the console rotates the salt, which ends every other session, and hands THIS browser
   a fresh cookie — so it stays signed in. */
function PasswordItem() {
  const [open, setOpen] = useState(false);
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null);
  const close = () => { setOpen(false); setCurrent(""); setNext(""); setAgain(""); };
  const ready = !!current && !!next && !!again;
  const change = () => {
    /* One slip in a password nobody has typed before is a lockout, so the second box is checked here and again by the server. */
    if (next !== again) { setSaid({ text: "The two new passwords are not the same. Nothing was changed.", bad: true }); return; }
    setBusy(true);
    setSaid(null);
    api("/password", { method: "POST", body: { current, new: next, confirm: again } })
      .then(() => { close(); setSaid({ text: "changed — every other session has ended; this browser stays signed in" }); })
      .catch((e: unknown) => setSaid({ text: errorText(e), bad: true }))
      .finally(() => setBusy(false));
  };
  return (
    <Item id="set-password" title="Password" desc="Signs you in on this network. Changing it ends every other signed-in session."
      below={<>
        {open ? (
          <div className="mt-2 flex flex-wrap items-end gap-2">
            <Field label="current" type="password" value={current} autoComplete="current-password"
              onChange={(e) => setCurrent(e.target.value)} />
            <Field label="new" type="password" value={next} autoComplete="new-password"
              onChange={(e) => { setNext(e.target.value); setSaid(null); }} />
            <Field label="new again" type="password" value={again} autoComplete="new-password"
              onChange={(e) => { setAgain(e.target.value); setSaid(null); }} />
            <Button primary busy={busy} disabled={!ready} title={ready ? undefined : "Fill in all three boxes first"} onClick={change}>Change</Button>
            <Button onClick={close}>Cancel</Button>
          </div>
        ) : null}
        <Said text={said?.text ?? null} bad={said?.bad} />
      </>}>
      {open ? null : <Button onClick={() => { setOpen(true); setSaid(null); }}>Change</Button>}
    </Item>
  );
}

function Connects() {
  const status = useResource<ConnectStatus>(() => api<ConnectStatus>("/connect/status"), []);
  /* A failed read keeps the last good one in `data`; drawing it would show a connector as connected, with a live
     Disconnect, after the read that would say otherwise failed. The error wins, as in `Loaded`. */
  const items = status.error ? [] : status.data?.items ?? [];
  if (!items.length && !status.error) return null;
  return (
    <>
      <div id="set-connected" />
      <Label>Connected accounts</Label>
      <Group label="connected accounts">
        {status.error ? (
          <Item title="Not loaded" below={<Said text={`the accounts did not load: ${status.error}`} bad />}>
            <Button onClick={status.reload}>Try again</Button>
          </Item>
        ) : null}
        {items.map((item) => (
          <ConnectRow key={item.slug} item={item} reachable={status.data?.hostd_reachable !== false}
            onChanged={status.reload} />
        ))}
      </Group>
    </>
  );
}

/* Three states, one control each: no OAuth client yet → "Connect Google" asks for the client's id and secret (they go straight to hostd and
   never come back); a client and no consent → Connect; connected → Disconnect, confirmed in
   place with the manifest's own sentence and the siblings it takes with it. */
/* Exported for the start-flow regression test; not imported by any surface. */
export function ConnectRow({ item, reachable, onChanged }: {
  item: Connector; reachable: boolean; onChanged: () => void;
}) {
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const [client, setClient] = useState<{ id: string; secret: string } | null>(null);
  const [confirming, setConfirming] = useState(false);
  const fail = (e: unknown) => setSaid({ text: errorText(e), bad: true });
  const run = (call: () => Promise<unknown>) => {
    setBusy(true);
    setSaid(null);
    call().catch(fail).finally(() => setBusy(false));
  };
  const start = () => run(() =>
    api<{ url?: string }>(`/connect/${encodeURIComponent(item.slug)}/start`, { method: "POST" })
      .then((got) => { if (got.url) openConsent(got.url, onChanged); else onChanged(); }));
  const saveClient = () => run(() =>
    api("/connect/client", { method: "POST",
      body: { vendor: item.vendor, client_id: client?.id.trim(), client_secret: client?.secret.trim() } })
      .then(() => { setClient(null); setSaid({ text: `the ${item.vendor} client is held by the credential boundary` }); onChanged(); }));
  /* `acknowledge` because the confirm step named every sibling this revokes with it;
     without it the server refuses rather than killing a connector by omission. */
  const disconnect = () => run(() =>
    api(`/connect/${encodeURIComponent(item.slug)}/disconnect?acknowledge=true`, { method: "POST" })
      .then(() => { setConfirming(false); setSaid({ text: "disconnected" }); onChanged(); }));
  const known = reachable && item.live.known;
  const vendorName = item.vendor.charAt(0).toUpperCase() + item.vendor.slice(1);
  const state = !known ? "the credential boundary is not answering"
    : item.live.connected ? `connected${item.live.account ? ` · ${item.live.account}` : ""}`
      : "not connected";
  let control;
  if (!known) {
    control = null;
  } else if (item.live.connected) {
    const also = (item.siblings || []).map((one) => one.name).join(" and ");
    control = !confirming ? (
      <Button busy={busy} onClick={() => setConfirming(true)}>Disconnect</Button>
    ) : (
      <span className="flex flex-wrap items-center gap-2">
        <span className="text-meta text-fg-dim">
          {item.manifest?.disconnect || "revoke it with the vendor?"}
          {also ? ` This also disconnects ${also}.` : ""}
        </span>
        <Button tone="stop" busy={busy} onClick={disconnect}>Disconnect</Button>
        <Button onClick={() => setConfirming(false)}>Keep it</Button>
      </span>
    );
  } else if (!item.live.client_configured) {
    control = client === null ? (
      <Button onClick={() => setClient({ id: "", secret: "" })}>Connect {vendorName}</Button>
    ) : (
      <span className="flex flex-wrap items-end gap-2">
        <Field label={`${item.vendor} client id`} mono value={client.id}
          onChange={(e) => setClient({ ...client, id: e.target.value })} />
        <Field label={`${item.vendor} client secret`} mono type="password" value={client.secret}
          onChange={(e) => setClient({ ...client, secret: e.target.value })} />
        <Button primary busy={busy} disabled={!client.id.trim() || !client.secret.trim()}
          title={client.id.trim() && client.secret.trim() ? undefined : "Type both first"} onClick={saveClient}>Save</Button>
        <Button onClick={() => setClient(null)}>Cancel</Button>
      </span>
    );
  } else {
    control = <Button busy={busy} onClick={start}>Connect</Button>;
  }
  return (
    <Item title={item.name} desc={<span className="font-mono text-meta">{state}</span>}
      below={<Said text={said?.text ?? null} bad={said?.bad} />}>
      {control}
    </Item>
  );
}
