/* Settings › Privacy and asking › Advanced › Plugin risk level, per plugin (`docs/specs/plugins.md`): the tier it was computed at beside the tier it is held to, and the
 * runtime its room asks for. A tap writes `PUT /plugins/{name}/settings {tier_override}` or `{runtime}` and the page reads the plugin again, so the line the
 * console wrote for its activity is what it then shows. The engine's list decides what can be chosen: a runtime it does not list is drawn off, with the reason, and cannot be
 * picked; one a plugin already asks for (saved before, or the engine changed) stays shown and says it will not start. */
import { useState } from "react";

import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { ChangeLines } from "../../kernel/ui/ChangeLines";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Button, Card } from "../../kernel/ui/kit";
import { Seg } from "../../kernel/ui/Seg";
import { Loaded } from "../../kernel/ui/State";
import type { Plugin, PluginDetail } from "../plugins/types";

const TIERS = ["low", "medium", "high"];
/** The runtimes a room may ask for (the keys are the engine's own names, and what is written), each said as a person says it and with a word for what it is. */
const RUNTIMES = [
  { key: "runc", label: "Standard", hint: "runc, the standard container runtime" },
  { key: "runsc", label: "Stronger isolation", hint: "runsc, gVisor: a user-space kernel between the sandbox and the machine" },
  { key: "kata", label: "Strongest isolation", hint: "kata, Kata Containers: each sandbox in its own lightweight VM" },
];
export const NOT_INSTALLED = "Not installed on this machine";
const HELP = "A connector's risk level sets where its tools start, which Allows are warned about and whether its folders are read-only. It changes no switch you set.";

function Overrides({ plugin, detail, reload }: { plugin: Plugin; detail: PluginDetail; reload: () => void }) {
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const { tier, runtime } = detail;
  const put = (body: Record<string, unknown>) => {
    setBusy(true);
    setSaid(null);
    api(`/plugins/${encodeURIComponent(plugin.name)}/settings`, { method: "PUT", body })
      .then(reload)
      .catch((e: unknown) => setSaid(errorText(e)))
      .finally(() => setBusy(false));
  };
  /* A runtime the engine does not list cannot be picked (the one already asked for stays on show, so the page can say it will not start). With no list, nothing is known: nothing is off. */
  const options = RUNTIMES.map(({ key, label, hint }) => {
    const missing = runtime?.listed != null && !runtime.listed.includes(key) && key !== runtime.wanted;
    return { key, label, hint: missing ? `${NOT_INSTALLED}. ${hint}` : hint, disabled: missing };
  });
  const missing = options.filter((o) => o.disabled).map((o) => o.label);
  const wanted = RUNTIMES.find((r) => r.key === runtime?.wanted)?.label ?? runtime?.wanted;
  if (!tier) return <p className="m-0 text-meta text-fg-dim">It is off, so there is nothing to set here. Its page says why.</p>;
  const held = tier.in_force;
  return (
    <div className="flex flex-col gap-3">
      <div>
        <Seg label={`Risk level of ${plugin.title}`} busy={busy} value={held} options={TIERS.map((key) => ({ key, label: key }))}
          onChange={(key) => { if (key !== held) put({ tier_override: key }); }} />
        <span className="ml-3 text-meta text-fg-dim">{tier.reason}</span>
        {tier.override ? <Button size="xs" ghost label="Use the suggested level" onClick={() => put({ tier_override: null })}>Use the suggested level</Button> : null}
      </div>
      {runtime ? (
        <div>
          <p className="m-0 mb-1 text-meta text-fg-dimmer">How isolated its sandbox is</p>
          <Seg label={`Isolation of ${plugin.title}`} busy={busy} value={runtime.wanted} options={options}
            onChange={(key) => { if (key !== runtime.wanted) put({ runtime: key }); }} />
          {missing.length ? <p className="m-0 mt-1 text-meta text-fg-dimmer">{`${missing.join(" and ")}: ${NOT_INSTALLED.toLowerCase()}.`}</p> : null}
          <Said bad={runtime.listed !== null && runtime.effective === null}
            text={runtime.listed === null ? "Could not check which kinds of isolation this machine has."
              : runtime.effective === null ? `${plugin.title} is set to ${wanted}, which is ${NOT_INSTALLED.toLowerCase()}, so it will not start. Pick another.` : null} />
        </div>
      ) : null}
      <Said text={said} bad />
      <ChangeLines lines={detail.changes ?? []} plain />
    </div>
  );
}

function One({ plugin }: { plugin: Plugin }) {
  const found = useResource<PluginDetail>(() => api<PluginDetail>(`/plugins/${encodeURIComponent(plugin.name)}`), [plugin.name]);
  return (
    <Card title={plugin.title}>
      <div role="region" aria-label={plugin.title}>
        <Loaded resource={found} skeleton={2} read="this connector" missing={{ title: "No connector by that name." }}>
          {(detail) => <Overrides plugin={plugin} detail={detail} reload={found.reload} />}
        </Loaded>
      </div>
    </Card>
  );
}

/** A plugin whose install is still on its way has a row and no page, so there is nothing to set on it yet. */
const installed = (rows: Plugin[]) => rows.filter((row) => row.job === undefined);

export default function PluginAdvanced() {
  const list = useResource<Plugin[]>(() => api<Plugin[]>("/plugins"), []);
  return (
    <section aria-label="connector overrides">
      <h3 className="m-0 mb-1 text-ui font-semibold text-fg-dim">Connector risk level</h3>
      <p className="m-0 mb-3 max-w-prose text-meta text-fg-dimmer">{HELP}</p>
      <Loaded resource={list} read="the connectors" skeleton={3} isEmpty={(rows) => installed(rows).length === 0}
        empty={{ title: "No connector is installed.", hint: "Add one from Connectors, and its risk level and isolation are here." }}>
        {(rows) => <div className="flex flex-col gap-gap">{installed(rows).map((row) => <One key={row.name} plugin={row} />)}</div>}
      </Loaded>
    </section>
  );
}
