/* The plugins tab: the plugins the space names, one row each, as the prototype draws a space's plugins (a tile, the name, where it comes from, its tier
 * and its state, a way in), then "Add a plugin". Each is read from what the checked list and the installed list say of it: installed (the row opens its
 * page), or one tap to start its install, which opens the install card and installs nothing by itself. A name that is not on the checked list (a registry
 * name, or a plugin the list does not hold yet) is shown as written with no button, since the checked list is the one source the card installs from.
 * WHICH CHATS USE THEM heads the tab, from the read a chat's run is offered by (`kernel/lib/chatPlugins.ts`), and an installed plugin's
 * row sets it for this space's chats or for every chat (`PUT /chat-plugins/{name}`). */
import { Suspense, lazy, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import type { SpaceRow } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Icon } from "../../kernel/ui/Icon";
import { Button } from "../../kernel/ui/kit";
import { PluginAvatar } from "../../kernel/ui/PluginAvatar";
import { StateTag } from "../../kernel/ui/PluginState";
import { Shown } from "../../kernel/ui/Shown";
import { Loaded } from "../../kernel/ui/State";
import { TierMark } from "../../kernel/ui/Tier";
import { installedOf, setupSentence } from "../../kernel/lib/spaces";
import { named, offLine, useChatPlugins } from "../../kernel/lib/chatPlugins";
import { Seg } from "../../kernel/ui/Seg";
import type { Checked, Plugin } from "../plugins/types";
import { PLUGINS, SETUP } from "./words";

const AddPlugin = lazy(() => import("./AddPlugin"));

const CHECKED = "checked:";
const ROW = "relative flex items-center gap-3 border-t border-line px-4 py-3 first:border-t-0 max-nav:flex-wrap";

export function PluginsTab({ space, onNamed }: { space: SpaceRow; onNamed: () => void }) {
  const checked = useResource<Checked[]>(() => api<Checked[]>("/plugins/checked"), []);
  const installed = useResource<Plugin[]>(() => api<Plugin[]>("/plugins"), []);
  /* WHAT THE TAB LISTS IS WHAT THE PAGE COUNTS (`needs.ts`): the plugins the space names that are installed, and the ones on the checked list that are not, each as "Needs setup". A name the checked list does not hold
     and nothing installed answers to (the old Homelab's Grafana) is not listed: it cannot be set up from here, and a space does not list what is not installed and cannot be. */
  const held = Array.isArray(installed.data) ? installed.data : null;
  const sources = space.plugins.filter((source) => held === null || installedOf([source], held).length > 0
    || (Array.isArray(checked.data) && checked.data.some((e) => `checked:${e.name}` === source)));
  const navigate = useNavigate();
  const [starting, setStarting] = useState<string | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [moved, setMoved] = useState(0);
  const [moving, setMoving] = useState<string | null>(null);
  const reach = useChatPlugins(space.name, moved);
  const set = (name: string, every: boolean) => {
    setMoving(name);
    setSaid(null);
    api(`/chat-plugins/${encodeURIComponent(name)}`, { method: "PUT", body: { every_chat: every } })
      .catch((error: unknown) => setSaid(`Not changed: ${errorText(error)}`))
      .finally(() => { setMoving(null); setMoved((n) => n + 1); });
  };
  const start = (name: string) => {
    setStarting(name);
    setSaid(null);
    api<{ job: string }>("/plugins/install", { method: "POST", body: { source: `${CHECKED}${name}` } })
      .then(({ job }) => navigate(`/plugins/install/${encodeURIComponent(job)}`))
      .catch((error: unknown) => { setSaid(`Not started: ${errorText(error)}`); setStarting(null); });
  };
  const add = (
    <div className="mt-4">
      <Button line onClick={() => setAdding(true)}><span className="inline-flex items-center gap-1.5"><Icon name="plus" size={14} />{PLUGINS.add}</span></Button>
      {adding ? (
        <Suspense fallback={null}>
          <AddPlugin space={space.name} named={space.plugins} onNamed={onNamed} onClose={() => setAdding(false)} />
        </Suspense>
      ) : null}
    </div>
  );
  const title = reach.data?.title ?? space.title;
  return (
    <section aria-label={PLUGINS.title}>
      {reach.data && !reach.error ? (
        <div data-testid="space-plugin-rule" className="card mb-4 p-4">
          <div className="text-lead font-medium text-fg">{PLUGINS.rule}</div>
          <div className="break-words text-body text-fg-dim">
            {reach.data.unread ? offLine(reach.data.unread)
              : PLUGINS.ruleLine(title, named(reach.data.here.filter((p) => p.every_chat && !p.own).map((p) => p.title)))}
          </div>
        </div>
      ) : null}
      {sources.length ? (
        <Loaded resource={checked} read="the checked list" skeleton={2} skeletonShape="row" isEmpty={() => false}>
          {(list) => (
            <ul aria-label={PLUGINS.list} className="card m-0 list-none overflow-hidden p-0">
              {sources.map((source) => {
                const name = source.startsWith(CHECKED) ? source.slice(CHECKED.length) : null;
                const entry = name === null ? undefined : list.find((e) => e.name === name);
                const plugin = entry?.installed ? installed.data?.find((p) => p.name === entry.name) : undefined;
                const tier = plugin?.tier ?? entry?.tier;
                const mine = plugin ? reach.data?.here.find((p) => p.name === plugin.name) : undefined;
                return entry ? (
                  <li key={source} className={ROW}>
                    <PluginAvatar name={entry.title} />
                    <div className="min-w-0 flex-1">
                      {entry.installed ? (
                        <Link to={`/plugins/${encodeURIComponent(entry.name)}`} className="truncate text-lead font-medium text-fg no-underline after:absolute after:inset-0 hover:underline">{entry.title}</Link>
                      ) : <b className="block truncate text-lead font-medium text-fg">{entry.title}</b>}
                      <div className="text-body text-fg-dim">{entry.installed ? PLUGINS.checked : setupSentence(entry.blurb) ? SETUP.tag : PLUGINS.notInstalled}</div>
                    </div>
                    {tier ? <span className="max-nav:hidden"><TierMark tier={tier} /></span> : null}
                    {plugin ? <StateTag state={plugin.state} code={plugin.code} /> : null}
                    {plugin && mine ? (
                      <span className="relative max-nav:order-last max-nav:basis-full max-nav:pl-12"><Seg small radio label={PLUGINS.where(entry.title)} value={mine.set ? "every" : "only"} busy={moving === plugin.name}
                        onChange={(key) => set(plugin.name, key === "every")}
                        options={[{ key: "only", label: PLUGINS.only, hint: PLUGINS.onlyHint }, { key: "every", label: PLUGINS.every, hint: PLUGINS.everyHint }]} /></span>
                    ) : null}
                    {entry.installed ? <Icon name="chevron-right" size={16} className="text-fg-dimmer" />
                      : setupSentence(entry.blurb) ? <span className="relative"><Button size="xs" to="/plugins/marketplace" label={`${SETUP.button} ${entry.title}`}>{SETUP.button}</Button></span>
                      : <span className="relative"><Button size="xs" label={`Add ${entry.title}`} busy={starting === entry.name} onClick={() => start(entry.name)}>{PLUGINS.addOne}</Button></span>}
                  </li>
                ) : (
                  <li key={source} className={ROW}>
                    <PluginAvatar name={name ?? source.split("/").pop()} />
                    <div className="min-w-0 flex-1">
                      <b className="block break-words font-mono text-ui font-medium text-fg"><Shown text={source} /></b>
                      <div className="text-body text-fg-dim">{source.startsWith(CHECKED) ? PLUGINS.unlisted : PLUGINS.registry}</div>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </Loaded>
      ) : <p className="m-0 text-body text-fg-dim">{space.plugins.length ? PLUGINS.noneSet : PLUGINS.none}</p>}
      <Said text={said ?? (installed.error ? `Could not read your connectors, so no state is drawn: ${installed.error}` : null)} bad />
      {add}
    </section>
  );
}
