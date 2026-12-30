/* Settings › Setup, as the prototype draws it: the starter setup in force with the spaces it brings, Switch starter setup, and Run setup again. Switching is the first-run step again,
 * after one question ("Switch to Documents? This will ask to install 2 plugins."): the choice is remembered (`setup.preset`), each of the preset's spaces the owner does not hold is
 * asked for, and a card is started for each of those and for each plugin it suggests that is not installed. It installs nothing, removes nothing and rearranges nothing the owner has:
 * every card waits for its tap, and the spaces and plugins already there stay. Choosing the one in force again does nothing. */
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import type { SpacePreset } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { spaceIcon } from "../../kernel/lib/spaces";
import { useResource } from "../../kernel/lib/useResource";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Icon } from "../../kernel/ui/Icon";
import { Button } from "../../kernel/ui/kit";
import { Seg } from "../../kernel/ui/Seg";
import { Sheet } from "../../kernel/ui/Sheet";
import { Shown } from "../../kernel/ui/Shown";
import type { Checked } from "../plugins/types";
import { startable, startPreset } from "../../kernel/lib/startcards";
import { Group, Item, type Save, type SettingsPayload } from "./parts";

/** The sentence under a switch: what was started and where it waits, or what did not start. */
function told(out: { started: string[]; spaces: string[]; failed: { title: string; why: string }[] }): string {
  const cards = out.started.length + out.spaces.length;
  const ok = cards ? `${cards} card${cards === 1 ? " waits" : "s wait"} for your OK in Connectors.` : "Nothing new to start: what it brings is already there or waiting.";
  return out.failed.length ? `${ok} Not started: ${out.failed.map((f) => `${f.title} (${f.why})`).join("; ")}.` : ok;
}

/** What switching would start: the spaces it does not hold yet and the plugins it suggests that are not installed, each one card waiting for its tap. */
function brings(chosen: SpacePreset, checked: Checked[]): string {
  const spaces = chosen.spaces.filter((s) => !s.held).length;
  const plugins = chosen.picks.filter((source) => startable(source, checked)).length;
  const parts = [spaces ? `${spaces} ${spaces === 1 ? "space" : "spaces"}` : "", plugins ? `${plugins} ${plugins === 1 ? "connector" : "connectors"}` : ""].filter(Boolean);
  return parts.length ? `This will ask to install ${parts.join(" and ")}. Nothing is installed until you approve each.` : "It has nothing new to install, so nothing changes but the choice.";
}

/** The question a switch asks first: it files install cards, so it is not one tap. */
function SwitchSheet({ chosen, checked, onSwitch, onClose }: { chosen: SpacePreset; checked: Checked[]; onSwitch: () => void; onClose: () => void }) {
  return (
    <Sheet title={`Switch to ${chosen.name}?`} place="center" width="w-[min(26rem,92vw)]" onClose={onClose} description={brings(chosen, checked)}>
      <div className="flex justify-end gap-2 px-4 pb-4 pt-4">
        <Button onClick={onClose}>Cancel</Button>
        <Button primary onClick={onSwitch}>Switch</Button>
      </div>
    </Sheet>
  );
}

export function Setup({ settings, save, reload }: { settings: SettingsPayload; save: Save; reload: () => void }) {
  const go = useNavigate();
  const presets = useResource<SpacePreset[]>(() => api<SpacePreset[]>("/spaces/presets"), []);
  const checked = useResource<Checked[]>(() => api<Checked[]>("/plugins/checked"), []);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null);
  const [rerun, setRerun] = useState<string | null>(null);
  const [asking, setAsking] = useState<string | null>(null);
  const kept = String(settings.settings.find((s) => s.key === "setup.preset")?.value ?? "");
  const list = presets.data ?? [];
  const now = list.find((p) => p.id === kept);

  /* A press asks first; Switch is what acts. */
  const ask = (id: string) => { if (id !== kept && list.some((p) => p.id === id)) setAsking(id); };
  const switchTo = (id: string) => {
    const chosen = list.find((p) => p.id === id);
    setAsking(null);
    if (!chosen || id === kept) return;
    setBusy(true);
    setSaid(null);
    const picks = chosen.picks.filter((source) => startable(source, checked.data ?? [])).map((source) => source.slice("checked:".length));
    startPreset(chosen, picks, checked.data ?? [], true)
      .then((out) => { setSaid({ text: told(out), bad: out.failed.length > 0 }); reload(); presets.reload(); checked.reload(); })
      .catch((e: unknown) => setSaid({ text: `Not switched: ${errorText(e)}`, bad: true }))
      .finally(() => setBusy(false));
  };

  /* The first-run steps again, from the start: `setup.state` back to new, then the steps. Nothing they set up is deleted. */
  const run = () => {
    setBusy(true);
    setRerun(null);
    save("setup.state", "new").then(() => go("/welcome")).catch((e: unknown) => setRerun(`Not started: ${errorText(e)}`)).finally(() => setBusy(false));
  };

  return (
    <>
      <Group label="setup">
        <Item id="set-starter-setup" title={now ? <>Starter setup: <Shown text={now.name} /></> : "Starter setup: not chosen yet"}
          desc={now ? <Shown text={now.layout} /> : "Pick one below to start its spaces. Chat, memory and web search work without any."}>
          {now ? <span aria-hidden="true" className="grid size-9 shrink-0 place-items-center rounded-m bg-surface-3 text-fg-dim"><Icon name={spaceIcon(now.icon)} size={18} /></span> : null}
        </Item>
        <Item id="set-switch-setup" title="Switch starter setup" desc="Starts the cards for its spaces and connectors. Nothing is installed until you approve each, and nothing is removed."
          below={<><Said text={presets.error ? `The presets could not be read: ${presets.error}` : said?.text ?? null} bad={Boolean(presets.error) || said?.bad} /></>}>
          {/* Five names do not fit one line of a phone: they wrap, each a full-height tap. */}
          {list.length ? (
            <div className="max-nav:w-full max-nav:[&_.seg]:flex max-nav:[&_.seg]:w-full max-nav:[&_.seg]:flex-wrap max-nav:[&_.seg_button]:min-h-11 max-nav:[&_.seg_button]:flex-1 max-nav:[&_.seg_button]:justify-center">
              <Seg label="Starter setup" busy={busy} value={kept} onChange={ask} options={list.map((p) => ({ key: p.id, label: p.name }))} />
            </div>
          ) : null}
        </Item>
        <Item id="set-run-setup" title="Run setup again" desc="The first-run steps, from the start. Nothing is deleted." below={<Said text={rerun} bad />}>
          <Button size="xs" line busy={busy} onClick={run}>Run setup</Button>
        </Item>
      </Group>
      {asking && list.find((p) => p.id === asking) ? <SwitchSheet chosen={list.find((p) => p.id === asking)!} checked={checked.data ?? []} onSwitch={() => switchTo(asking)} onClose={() => setAsking(null)} /> : null}
    </>
  );
}
