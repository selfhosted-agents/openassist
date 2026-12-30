/* New space, as the prototype draws it: pick a template, see what it pre-picks, name the space, Create. Create makes no space. It asks for one (`POST /spaces`, which
 * keeps a draft), starts the install card of that space, which is the plugins' one card and its one tap, and starts the card of each pick the checked list holds:
 * every one waits for the owner, so nothing installs because a template named it, and the space is there only once its card is taken (`/plugins/install/<job>`).
 * A template that suggests no plugin and reads nothing on a clock (Custom) runs nothing: the ask makes it (`made`), and Create opens the new space with no card. */
import { Suspense, lazy, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";

import type { SpaceAsked, SpaceTemplate } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Field } from "../../kernel/ui/Field";
import { Icon } from "../../kernel/ui/Icon";
import { Button, Page } from "../../kernel/ui/kit";
import { Failed, Skeleton } from "../../kernel/ui/State";
import { Tag } from "../../kernel/ui/Tag";
import type { Checked } from "../plugins/types";
import { startable, startSource } from "../../kernel/lib/startcards";
import { PackFold, splitPack, TemplateRadio, useTemplates } from "../../kernel/ui/SpaceTemplates";
import { BADGE, NEW, PATH, SETUP } from "./words";
import { setupSentence, TITLE_MAX } from "../../kernel/lib/spaces";
import { useSources } from "./Sources";

/* Radix rides this chunk (the lazy rule `ui/Sheet.tsx` states). */
const AddFolder = lazy(() => import("./AddFolder"));

const H2 = "m-0 mb-3 text-lead font-semibold text-fg";
const DEFAULT = "documents";

/** Where a pick stands, by what the checked list holds now: on the list and installed, on the list and to come as the next card, a `checked:` source this build's list does not hold yet
 *  (`later`: NOT DRAWN, a template offers only what installs), or one that is not started from here (a registry name, a package). None until the list is read. */
function standing(pick: SpaceTemplate["picks"][number], list: Checked[] | null): "installed" | "next" | "setup" | "later" | "elsewhere" | null {
  if (list === null) return null;
  if (!pick.source.startsWith("checked:")) return "elsewhere";
  const entry = list.find((e) => `checked:${e.name}` === pick.source);
  return !entry ? "later" : entry.installed ? "installed" : setupSentence(entry.blurb) ? "setup" : "next";
}

/** What a pick that "needs setup" says is missing, in the checked list's own sentence without its lead ("add your address for apps to your lab file."): the Marketplace and the space's widget say the same of it. */
const missing = (pick: SpaceTemplate["picks"][number], list: Checked[] | null): string | null => {
  const said = setupSentence(list?.find((e) => `checked:${e.name}` === pick.source)?.blurb);
  return said ? said.replace(/^Needs setup:\s*/, "").replace(/^./, (c) => c.toUpperCase()) : null;
};

/** Step 3's Folders row of a template that reads folders: the folders the Files plugin already holds, and "Choose folders", the same sheet the space's Sources tab adds a folder with, when
 *  the plugin is installed and takes more than one; otherwise it says where the folders are chosen, and draws no button that would do nothing. */
function FolderRow({ template, space }: { template: SpaceTemplate; space: SpaceTemplate["space"] }) {
  const sources = useSources(space.plugins);
  const [open, setOpen] = useState(false);
  const held = (sources.data?.rows ?? []).filter((row) => row.icon === "folder" && row.takeBack).map((row) => row.title);
  const add = sources.data?.add;
  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-body font-semibold text-fg-dim">{template.reads.label}</span>
      <div className="flex flex-wrap items-center gap-3">
        <span className="font-mono text-ui text-fg-dim [overflow-wrap:anywhere]">{held.length ? held.join(", ") : template.reads.value}</span>
        {add?.kind === "folder" ? (
          <Button onClick={() => setOpen(true)}><span className="inline-flex items-center gap-1.5"><Icon name="folder" size={14} />{NEW.choose}</span></Button>
        ) : null}
      </div>
      {add && add.kind !== "folder" ? <span className="text-meta text-fg-dimmer">{NEW.foldersWhere}</span> : null}
      {open && add?.kind === "folder" ? (
        <Suspense fallback={null}>
          <AddFolder plugin={add.plugin} title={add.title} ceiling={add.ceiling} high={add.high} onAdded={() => { setOpen(false); sources.reload(); }} onClose={() => setOpen(false)} />
        </Suspense>
      ) : null}
    </div>
  );
}

function Form({ templates }: { templates: SpaceTemplate[] }) {
  const [asked] = useSearchParams();
  const go = useNavigate();
  /* The one the address names, else Documents, as the prototype opens it: what most people want a space for first. */
  const first = templates.find((t) => t.id === asked.get("t")) ?? templates.find((t) => t.id === DEFAULT) ?? templates[0]!;
  const [id, setId] = useState(first.id);
  const [typed, setTyped] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const checked = useResource<Checked[]>(() => api<Checked[]>("/plugins/checked"), []);
  const template = templates.find((t) => t.id === id) ?? first;
  const [anyone, pack] = splitPack(templates);
  /* The name is the template's own until the owner types one, and follows the template until then. */
  const name = typed ?? template.space.title;
  const list = checked.data ?? [];

  const create = async () => {
    setBusy(true);
    setSaid(null);
    try {
      const made = await api<SpaceAsked>(PATH.spaces, { method: "POST", body: { template: template.id, title: name } });
      /* A SPACE THAT RUNS NOTHING AND INSTALLS NOTHING IS MADE BY THE ASK ITSELF: a name and a button, and no card to read. */
      if (made.made) {
        go(`${PATH.spaces}/${encodeURIComponent(made.name)}`, { state: { made: made.title } });
        return;
      }
      const { job } = await startSource(made.source);
      /* The picks' cards wait beside the space's. One that cannot be started is left, and said, and does not hold the space back. */
      const left: string[] = [];
      const started: string[] = [];
      for (const pick of template.picks.filter((p) => startable(p.source, list))) {
        try { started.push((await startSource(pick.source)).job); } catch { left.push(pick.name); }
      }
      if (left.length) setSaid(`Not started: ${left.join(", ")}. Add ${left.length === 1 ? "it" : "them"} from the space's Connectors tab.`);
      /* The space's card names the cards this Create started beside it, so Cancel on it can cancel them too: nothing waits that the owner did not mean to keep. */
      /* `?space` is what makes the card's page a Spaces page (`nav.roomPath`): the door lit and the way back are Spaces, and the page is titled "Set up <space>". */
      go(`${PATH.plugins}/install/${encodeURIComponent(job)}?space${started.length ? `&with=${started.join(",")}` : ""}`);
    } catch (error) {
      setSaid(`Not created: ${errorText(error)}`);
      setBusy(false);
    }
  };

  return (
    <>
      <h2 className={H2}>{NEW.pick}</h2>
      <div role="radiogroup" aria-label="Template">
        {/* THE HOMELAB PACK IS FOLDED: its templates bring plugins that need services on your own network. Open when the address or the pick is one of them. */}
        <div className="grid grid-cols-1 gap-gap nav:grid-cols-3">
          {anyone.map((t) => <TemplateRadio key={t.id} template={t} on={t.id === template.id} onPick={() => setId(t.id)} />)}
        </div>
        <PackFold count={pack.length} open={Boolean(template.pack)}>
          <div className="grid grid-cols-1 gap-gap nav:grid-cols-3">
            {pack.map((t) => <TemplateRadio key={t.id} template={t} on={t.id === template.id} onPick={() => setId(t.id)} />)}
          </div>
        </PackFold>
      </div>
      <section aria-label={NEW.picks(template.name)} className="mt-8">
        <h2 className={H2}>{NEW.picks(template.name)}</h2>
        {template.picks.some((pick) => standing(pick, checked.data) !== "later") ? (
          <ul className="card m-0 list-none overflow-hidden p-0">
            {template.picks.filter((pick) => standing(pick, checked.data) !== "later").map((pick) => {
              const at = standing(pick, checked.data);
              return (
                <li key={pick.name} className="flex items-center gap-3 border-t border-line px-4 py-3 first:border-t-0">
                  <span aria-hidden="true" className="grid size-5 place-items-center rounded-[0.375rem] border-[1.5px] border-brand bg-brand text-brand-ink"><Icon name="check" size={13} /></span>
                  <div className="min-w-0 flex-1">
                    <div className="text-lead font-medium text-fg">{pick.name}</div>
                    {at === "setup" ? <div data-testid="pick-setup-says" className="text-body text-fg-dim">{missing(pick, checked.data)}</div> : null}
                    {/* A pick the list does not hold is not "Checked list": it says what is true of it, once. */}
                    <div className="flex items-center gap-1 text-meta font-medium text-fg-dimmer">
                      <Icon name={pick.kind === "checked" ? "check" : pick.kind === "registry" ? "globe" : pick.kind === "github" ? "gh" : "plugins"} size={12} />{BADGE[pick.kind]}
                    </div>
                  </div>
                  <span className="text-right text-body text-fg-dimmer">
                    {at === "installed" ? NEW.installed : at === "next" ? NEW.next : at === "elsewhere" ? NEW.elsewhere : at === "setup" ? <span data-testid="pick-setup"><b className="font-semibold text-fg-dim">{SETUP.tag}</b></span> : ""}
                  </span>
                </li>
              );
            })}
          </ul>
        ) : <div className="card p-8 text-center text-fg-dimmer">{NEW.none}</div>}
      </section>
      <section aria-label={NEW.sources} className="mt-8">
        <h2 className={H2}>{NEW.sources}</h2>
        <div className="card flex flex-col gap-4 p-4">
          <Field label={NEW.name} value={name} maxLength={TITLE_MAX} onChange={(e) => setTyped(e.target.value)} />
          {template.reads.folders ? <FolderRow key={template.id} template={template} space={template.space} /> : (
            <div className="flex flex-col gap-1.5">
              <span className="text-body font-semibold text-fg-dim">{template.reads.label}</span>
              <span className="font-mono text-ui text-fg-dim">{template.reads.value}</span>
            </div>
          )}
          <div className="flex items-center gap-3">
            <div className="min-w-0 flex-1"><div className="text-ui font-medium text-fg">{NEW.memory}</div><div className="text-body text-fg-dim">{NEW.memoryNote}</div></div>
            <Tag>{NEW.own}</Tag>
          </div>
        </div>
      </section>
      <Said text={said} bad />
      <div className="mt-5 flex justify-end gap-2.5">
        <Button to={PATH.spaces}>{NEW.cancel}</Button>
        <Button primary size="lg" busy={busy} busyLabel={NEW.creating} disabled={!name.trim()} title="A space needs a name" onClick={() => void create()}>{NEW.create}</Button>
      </div>
    </>
  );
}

export default function NewSpace() {
  const templates = useTemplates();
  return (
    <Page title={NEW.title} subtitle={NEW.subtitle}>
      {templates.error ? <Failed error={templates.error} read="the templates" retry={templates.reload} />
        : templates.data === null ? <Skeleton lines={3} shape="card" /> : <Form templates={templates.data} />}
    </Page>
  );
}
