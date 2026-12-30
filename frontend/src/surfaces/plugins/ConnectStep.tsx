/* The Google connect, from `DecideResult.connect`: one flow for each `oauth` secret the vault did not hold when the card was
 * accepted. A flow carries the sealed row it was started for, so the label names the service its own link opens, and a flow that does
 * not match a service the card showed (by name and by scopes) is refused rather than labelled. The link opens the consent in a tab of
 * its own, from a tap, so a browser does not block it; when the owner comes back the plugin is read again and the vault's own answer is
 * said. A flow that could not start says why in the console's own sentence, once, and the plugin is installed either way. A card that offers levels carries no link: the step
 * draws the plugin page's own picker, starting at Read, and the tap asks the plugin's door for the level picked (`POST /plugins/{name}/connect {level}`). */
import { useState } from "react";

import type { DecideResult, PluginCard } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { openConsent } from "../../kernel/lib/consent";
import { Button } from "../../kernel/ui/kit";
import { errorText } from "../../kernel/ui/feedback";
import { LevelPick, useStart } from "./SignIn";
import { minutes, providerOf, unmatched, NO_START } from "./words";

type Flow = NonNullable<DecideResult["connect"]>[number];

/** The scopes the flow asks for are the card's for its service: the same set, whatever the order. */
const shown = (card: PluginCard, flow: Flow) => card.services.some((s) => s.provider === flow.service
  && s.scopes.length === (flow.scopes ?? []).length && s.scopes.every((scope) => flow.scopes?.includes(scope)));

/** The owner picks how far to go; no link exists until they tap. */
function Levels({ flow, plugin, levels }: { flow: Flow; plugin: string; levels: NonNullable<Flow["levels"]> }) {
  const provider = providerOf(flow.service ?? "");
  const [level, setLevel] = useState(levels[0]?.id ?? "");
  const [back, setBack] = useState<string | null>(null);
  const reread = () => api<{ secrets?: { name: string; held: boolean }[] }>(`/plugins/${encodeURIComponent(plugin)}`)
    .then((one) => setBack(one.secrets?.find((s) => s.name === flow.name)?.held ? "Connected." : "Not connected yet."))
    .catch((e: unknown) => setBack(`Could not read the connector: ${errorText(e)}`));
  const { busy, said, start } = useStart(plugin, flow.name, provider, () => { void reread(); });
  return (
    <li className="flex flex-col items-start gap-2">
      <LevelPick levels={levels} value={levels.find((l) => l.id === level) ?? levels[0]!} onChange={setLevel} />
      <Button primary busy={busy} onClick={() => start({ level })}>{`Sign in with ${provider}`}</Button>
      {back ?? said ? <span role="status" className="text-meta text-fg">{back ?? said}</span> : null}
    </li>
  );
}

function Step({ flow, plugin }: { flow: Flow; plugin: string }) {
  const [said, setSaid] = useState<string | null>(null);
  if (!flow.url && flow.levels?.length) return <Levels flow={flow} plugin={plugin} levels={flow.levels} />;
  /* The sentence is the console's, for the owner (`HostdConnect.start`): one paragraph, with the plugin's page one tap away under it, where the sign-in is offered when it can be. */
  if (!flow.url) return <li><p className="m-0 text-meta text-fg-dim">{flow.says || NO_START}</p></li>;
  const back = () => api<{ secrets?: { name: string; held: boolean }[] }>(`/plugins/${encodeURIComponent(plugin)}`)
    .then((one) => setSaid(one.secrets?.find((s) => s.name === flow.name)?.held ? "Connected." : "Not connected yet."))
    .catch((e: unknown) => setSaid(`Could not read the connector: ${errorText(e)}`));
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <span className="font-mono text-meta text-fg-dim">{flow.name}</span>
      <Button primary onClick={() => openConsent(flow.url!, () => { void back(); })}>{`Sign in with ${providerOf(flow.service ?? "")}`}</Button>
      {flow.expires_in_s ? <span className="text-meta text-fg-dimmer">{`The link works for ${minutes(flow.expires_in_s)}.`}</span> : null}
      <ul aria-label={`${flow.service} asks for`} className="m-0 w-full list-none p-0 font-mono text-meta text-fg-dim break-all">
        {(flow.scopes ?? []).map((scope) => <li key={scope}>{scope}</li>)}
      </ul>
      {said ? <span role="status" className="text-meta text-fg">{said}</span> : null}
    </li>
  );
}

export function ConnectStep({ card, flows }: { card: PluginCard; flows: Flow[] }) {
  return (
    <ul aria-label="connect" className="m-0 flex list-none flex-col gap-2 p-0">
      {flows.map((flow) => (flow.url && !shown(card, flow)
        ? <li key={flow.name}><p className="m-0 text-meta text-fg-dim">{unmatched(flow.name)}</p></li>
        : <Step key={flow.name} flow={flow} plugin={card.name} />))}
    </ul>
  );
}
