/* `/vault`: every secret the product holds, and the three things the owner does to one: add, replace, forget. Three reads make the list: `GET /plugins`,
 * each plugin's own page for the secrets its spec names, and `GET /vault` for what is held (`rows.ts` joins them). No read carries a value: the vault
 * answers a name, a kind, a state and a time, and the page draws only that one is held. A plugin that cannot be read is one row of its own with a Retry,
 * above the rest, which stay usable: the vault is where a credential is pulled, so one bad plugin must not take Forget from the others, and the list
 * never reads as complete without it. A sign-in is connected and not typed, so a plugin's `oauth` grant is not a row.
 *
 * The access log (`GET /vault/audit`, `AccessLog.tsx`) is History's Keys tab (`/activity/keys`, which draws this component with `embedded`); the list says in one line that every use is recorded and leads
 * to it. `/vault/audit` is an old address that lands there. A custody log that will not write answers 503, and that reaches the page as a failure, never as "the vault is empty". Nothing here is drawn that is not built:
 * no unlock, import or other backend. */
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { api, ApiError } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { visible } from "../../kernel/lib/visible";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Button, Page } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { Loaded } from "../../kernel/ui/State";
import type { Plugin, PluginDetail } from "../plugins/types";
import { Add } from "./Add";
import { AccessLog, type AuditRead } from "./AccessLog";
import { Row } from "./Row";
import { CONNECTABLE, secretRows, type Held, type SecretRow, type Unread } from "./rows";

type Read = { rows: SecretRow[]; unread: Unread[] };

async function readRows(): Promise<Read> {
  const [plugins, vault] = await Promise.all([api<Plugin[]>("/plugins"), api<{ entries: Held[] }>("/vault")]);
  /* A row with a job is an install on its way: it has no sealed spec to name a secret yet. */
  const live = plugins.filter((p) => p.job === undefined);
  const reads = await Promise.allSettled(live.map((p) => api<PluginDetail>(`/plugins/${encodeURIComponent(p.name)}`)));
  const details: PluginDetail[] = [];
  const unread: Unread[] = [];
  reads.forEach((read, i) => {
    if (read.status === "fulfilled") details.push(read.value);
    /* A 404 is a plugin that went between the two reads, not one that failed. */
    else if (!(read.reason instanceof ApiError && read.reason.status === 404)) unread.push({ plugin: { name: live[i]!.name, title: live[i]!.title }, says: errorText(read.reason) });
  });
  return { rows: secretRows(details, vault.entries, unread.length > 0), unread };
}

function UnreadRow({ one, retry }: { one: Unread; retry: () => void }) {
  return (
    <li className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-t border-line px-4 py-3 first:border-t-0">
      <span className="min-w-0 text-ui text-stop [overflow-wrap:anywhere]"><bdi><Shown text={one.plugin.title} /></bdi>: its tokens could not be read — <Shown text={one.says} /></span>
      <span className="ml-auto"><Button size="xs" label={`Retry ${visible(one.plugin.title)}`} onClick={retry}>Retry</Button></span>
    </li>
  );
}

/** `embedded` draws the access log alone, as History's Keys tab, under that page's own head; without it the page is the list of secrets. */
export default function Vault({ embedded = false }: { embedded?: boolean }) {
  const rows = useResource<Read>(readRows, []);
  /* `?replace=<plugin>`: where a plugin's "Key rejected · Replace" leads. Its first row is opened (a typed key on Replace) and scrolled to. */
  const replace = useSearchParams()[0].get("replace");
  const onAudit = embedded;
  const [filter, setFilter] = useState<SecretRow | null>(null);
  const audit = useResource<AuditRead>(
    () => api(`/vault/audit${filter ? `?name=${encodeURIComponent(filter.secret)}&kind=${encodeURIComponent(filter.kind)}` : ""}`), [filter]);
  const [said, setSaid] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  /* A write puts a row in the access log, so both are read again. */
  const reload = () => { rows.reload(); audit.reload(); };
  if (onAudit) {
    return (
      <div className="flex flex-col gap-6">
        <Said text={said} />
        <AccessLog audit={audit} filter={filter?.secret ?? null} credentials={(rows.data?.rows ?? []).filter((r) => r.state !== "missing" && !CONNECTABLE.includes(r.kind))}
          chosen={filter?.key ?? ""} onFilter={setFilter} onSaid={setSaid} />
      </div>
    );
  }
  const add = <Button primary onClick={() => setAdding(true)}>Add secret</Button>;
  return (
    <Page title="Vault" subtitle="Keys and tokens your connectors and models use. Each goes only to its own sandbox, as a file." actions={add}>
      <div className="flex flex-col gap-6">
        <Said text={said} />
        <section aria-labelledby="secrets" className="flex flex-col gap-2.5">
          <h2 id="secrets" className="m-0 text-title font-semibold text-fg">
            Secrets {rows.data ? <span className="text-ui font-normal text-fg-dimmer tnum">{rows.data.rows.length}</span> : null}
          </h2>
          <Loaded resource={rows} read="the vault" says="Reading the vault…" skeleton={3} skeletonShape="row" firstRun isEmpty={(r) => !r.rows.length && !r.unread.length}
            empty={{ title: "The vault is empty.", hint: "A connector that needs a token lists it here, and a provider key you add lands here too." }}>
            {(list) => (<>
              <ul aria-label="secrets" className="m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest">
                {list.unread.map((one) => <UnreadRow key={one.plugin.name} one={one} retry={rows.reload} />)}
                {list.rows.map((row) => (
                  <Row key={row.key} row={row} reload={reload} onDone={setSaid}
                    open={replace !== null && row === list.rows.find((r) => r.plugin?.name === replace)} />
                ))}
              </ul>
              <p className="m-0 text-meta italic text-fg-dimmer">Values are never shown again after you add them. Every use is recorded. <Link to="/activity/keys" className="text-brand">See the key history</Link></p>
            </>)}
          </Loaded>
        </section>
      </div>
      {adding ? <Add named={rows.data?.rows.filter((r) => r.kind === "secret" && r.plugin).map((r) => ({ plugin: r.plugin!.name, title: r.plugin!.title, secret: r.secret })) ?? []} onClose={() => setAdding(false)} onStored={() => { setAdding(false); reload(); setSaid("Stored. The access log has a new row; the secret is not shown again."); }} /> : null}
    </Page>
  );
}
