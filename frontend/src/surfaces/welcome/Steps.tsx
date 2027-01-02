/* The five steps' bodies, as the prototype draws them: what it is for (a preset, `GET /spaces/presets`), how chatty (`assistant.proactivity`), which model
 * (`POST /providers/{slug}/enrol`, then `Trial`: its model and a test message), which plugins (`POST /plugins/install` for each, the install card each waits on), and the
 * first chat. Each is a body only; the flow, its footer and what each Continue does are `Welcome`'s. */
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import type { SpacePreset } from "../../contract/wire";
import type { Approval, DecideResult } from "../../kernel/lib/approvaltypes";
import { providerWord, standing, type Standable } from "../../kernel/lib/words";
import { spaceIcon } from "../../kernel/lib/spaces";
import type { Started } from "../../kernel/lib/startcards";
import { ApprovalCard } from "../../kernel/shell/ApprovalCard";
import type { Verb } from "../../kernel/shell/decisionRecords";
import { Icon } from "../../kernel/ui/Icon";
import { Field } from "../../kernel/ui/Field";
import { SpaceTile } from "../../kernel/ui/SpaceTile";
import { Button, Pill } from "../../kernel/ui/kit";
import { PluginAvatar } from "../../kernel/ui/PluginAvatar";
import { Shown } from "../../kernel/ui/Shown";
import { TierMark } from "../../kernel/ui/Tier";
import { Proactivity } from "../../kernel/ui/Proactivity";
import type { Setting } from "../settings/parts";
import { unsetEndpoint } from "./resume";
import { OLLAMA_SLUG, PlainError, Trial, modelWords, sameAddress, type Plain, type Trying } from "./Trial";

export type Provider = Standable & {
  slug: string; name?: string; group: string; on_machine?: boolean; needs_key?: boolean; has_key?: boolean; base_url?: string | null; suggest_chain_head?: string | null;
  /** What the owner approved for this endpoint: its address and whether it was declared free (`GET /providers`); null before any approval. */
  granted?: { base_url?: string | null; free?: boolean } | null;
};

/** WHAT A CUSTOM ENDPOINT'S FORM WOULD SEND that the endpoint does not already say: an address typed that is not the one it has, or, for an address already approved, the same address declared
 *  free (or not) differently. The declaration is part of what the owner approves (`POST /providers/{slug}/enrol` files a card for it), so a changed tick is an enrolment as a new address is,
 *  and it goes with the address in force. `waiting` is a card for this endpoint already on the page: it holds the change, and the tick is not sent again over it. */
export function endpointToSend(p: Provider | undefined, url: string, free: boolean, waiting: boolean): { base_url: string; free: boolean } | null {
  if (!p || p.group !== "custom") return null;
  const typed = url.trim();
  const moved = typed !== "" && !sameAddress(typed, p.base_url);
  const redeclared = !waiting && Boolean(p.granted && p.base_url) && free !== Boolean(p.granted?.free);
  return moved || redeclared ? { base_url: moved ? typed : p.base_url!, free } : null;
}

export type Entry = { name: string; title: string; tier: string; installed: boolean; blurb?: string;
  /** The optional pack it belongs to (`homelab`): never listed here unless the use case picks it. */
  pack?: string | null };

/** The words under a provider's name: what it is, from the flags the catalog carries. */
export function providerSays(p: Provider): string {
  /* A gateway the catalog names with what it is, in its own brackets ("FreeLLMAPI (free models, one endpoint)"), says that; the plain custom row says what any custom endpoint is. */
  const named = /[—(]\s*(.+?)\)?$/.exec(p.name ?? "")?.[1];
  if (p.group === "custom") return p.slug !== "custom" && named ? `${named.charAt(0).toUpperCase()}${named.slice(1)}.` : "Any service that works like OpenAI.";
  if (p.slug === OLLAMA_SLUG) return "Uses an Ollama already running on this machine. OpenAssist does not install or start it.";
  if (p.on_machine) return "Runs on your machine or network.";
  return p.needs_key ? "Needs your API key" : "No key needed.";
}

export const H1 = "m-0 text-center text-display font-bold text-fg";
export const LEAD = "m-0 mb-6 mt-2.5 text-center text-lead text-fg-dim";
const ROW = "flex min-h-14 w-full cursor-pointer items-center gap-3.5 border-0 border-t border-line bg-transparent px-4 py-3.5 text-left first:border-t-0 hover:bg-surface-2";

/** What a preset brings, as the card says it: the titles of its spaces, or that it connects nothing. */
export const brings = (p: SpacePreset): string => (p.spaces.length ? p.spaces.map((s) => s.title).join(" · ") : "Nothing connected");

/** `presets` is null while the use cases are read: the grid's place is held by four blank tiles, so nothing below it moves when they land. */
export function Preset({ presets, picked, pick }: { presets: SpacePreset[] | null; picked: string; pick: (id: string) => void }) {
  /* A use case of the homelab pack needs services on your own network, so it is behind one link, and drawn once it is asked for or already chosen. */
  const [more, setMore] = useState(false);
  const all = presets ?? [];
  const packed = all.filter((p) => p.pack);
  const shown = more || packed.some((p) => p.id === picked) ? all : all.filter((p) => !p.pack);
  return (
    <>
      <h1 className={H1}>What will you use it for?</h1>
      <p className={LEAD}>Sets up your first spaces and what Today shows. Change it any time.</p>
      {presets === null ? (
        <div data-testid="use-cases-loading" aria-busy="true" className="grid grid-cols-4 gap-3 max-[53.75rem]:grid-cols-2">
          {[0, 1, 2, 3].map((i) => <div key={i} className="skeleton h-44 rounded-l" />)}
        </div>
      ) : <div role="radiogroup" aria-label="Use case" className={`grid ${shown.length > 4 ? "grid-cols-5" : "grid-cols-4"} gap-3 max-[53.75rem]:grid-cols-2`}>
        {shown.map((p) => (
          <button key={p.id} type="button" role="radio" aria-checked={picked === p.id} onClick={() => pick(p.id)}
            className={`flex min-h-11 cursor-pointer flex-col gap-2 rounded-l border-2 bg-surface px-4 py-5 text-left [box-shadow:var(--shadow-1)] hover:[box-shadow:var(--shadow-2)] ${picked === p.id ? "border-brand" : "border-transparent"}`}>
            <SpaceTile icon={spaceIcon(p.icon)} />
            <h3 className="m-0 text-lead font-semibold text-fg"><Shown text={p.name} /></h3>
            <span className="text-body text-fg-dim"><Shown text={p.blurb} /></span>
            <span className="mt-auto pt-1.5 text-meta text-fg-dimmer"><Shown text={brings(p)} /></span>
          </button>
        ))}
      </div>}
      {packed.length && shown.length < all.length ? (
        <p className="m-0 mt-4 text-center text-body text-fg-dimmer">
          Run your own servers?{" "}
          <button type="button" onClick={() => setMore(true)} className="cursor-pointer border-0 bg-transparent p-0 text-body text-brand underline-offset-2 hover:underline">
            Show the Homelab pack
          </button>{" "}
          · it needs services on your own network.
        </p>
      ) : null}
    </>
  );
}

export function Chatty({ row, save }: { row: Setting | undefined; save: (key: string, value: unknown) => Promise<void> }) {
  return (
    <>
      <h1 className={H1}>How chatty should it be?</h1>
      <p className={LEAD}>Whether it speaks up on its own. It never contacts anyone for you.</p>
      <div className="mx-auto max-w-[40rem]">
        {row ? <Proactivity row={row} save={save} /> : <p role="alert" className="m-0 text-center text-body text-stop">This setting could not be read, so the dial is not drawn. You can set it later in Settings.</p>}
      </div>
    </>
  );
}

/** What the step's own question to the picked provider (its models) has heard: an answer is Connected, no answer yet is Checking, and a failure says which. */
type Heard = "checking" | "silent" | "unreachable" | undefined;
const heardOf = (ids: string[] | null, listing: Plain | null): Heard =>
  listing ? (listing.unreachable ? "unreachable" : "silent") : ids === null ? "checking" : undefined;

/** A row's one badge: what Models says of it once it is set up (Connected only while it answers, else why not), and where it runs before. */
function Status({ p, heard }: { p: Provider; heard?: Heard }) {
  if (unsetEndpoint(p)) return <Pill tone="neutral">Needs an address</Pill>;
  const now = p.state === "ready" ? standing(p, null, heard ?? "unasked") : null;
  return now ? <Pill tone={now.tone}>{now.word}</Pill> : <Pill tone={p.on_machine ? "here" : "sent"}>{p.on_machine ? "Local" : "Cloud"}</Pill>;
}

export function Model({ rows, picked, pick, key_, setKey, url, setUrl, free, setFree, cards, waits, onDecided, ceiling, chain, ids, listing, model, setModel, trying, skip, failed = null }: {
  rows: Provider[]; picked: string; pick: (slug: string) => void; key_: string; setKey: (v: string) => void; url: string; setUrl: (v: string) => void;
  /** An endpoint you run costs nothing per call (ticked), or may bill: what Models' sheet asks of the same endpoint. */
  free: boolean; setFree: (v: boolean) => void;
  /** The cards that approve the picked provider's new address, drawn here as Models draws them on its row: the address is approved where it was typed. */
  cards: Approval[];
  /** The one next step while that address waits, said over its card. */
  waits: string | null;
  onDecided: (verb: Verb, answered: Promise<DecideResult>) => void;
  /** The daily ceiling in dollars on models that bill you (`caps.metered_budget_usd_per_day`), said before a cloud model is saved. */
  ceiling: number;
  /** The chat chain in force: its first member answers a new chat. */
  chain: string[];
  ids: string[] | null; listing: Plain | null; model: string; setModel: (id: string) => void; trying: Trying;
  /** Why the step's last press did not go through, in plain words. */
  failed?: Plain | null;
  /** Going on without a working model, offered while a provider is picked and has not answered. */
  skip?: () => void;
}) {
  const row = rows.find((p) => p.slug === picked);
  const custom = row?.group === "custom";
  /* A MODEL THAT BILLS YOU: anything off this machine, and an endpoint you run unless it is ticked as free. The ceiling is said before such a model is saved. */
  const bills = Boolean(row && !row.on_machine && !(custom && free));
  /* The models are asked only of a provider that answers, and nothing typed is waiting to be sent. */
  const typed = Boolean(key_.trim()) || endpointToSend(row, url, free, cards.length > 0) !== null;
  /* The card is drawn under the list of providers, below the fold: it is brought into view once, when it arrives. */
  const waitsAt = useRef<HTMLDivElement>(null);
  const cardId = cards[0]?.id;
  useEffect(() => { if (cardId !== undefined) waitsAt.current?.scrollIntoView?.({ block: "start" }); }, [cardId]);
  return (
    <>
      <h1 className={H1}>Choose a model</h1>
      <p className={LEAD}>The model is what answers your chats. Pick where it runs; you can add a backup later.</p>
      <div role="radiogroup" aria-label="Model provider" className="card mx-auto max-w-[35rem] overflow-hidden p-0">
        {rows.map((p) => (
          <button key={p.slug} type="button" role="radio" aria-checked={picked === p.slug} onClick={() => pick(p.slug)} className={ROW}>
            <span aria-hidden="true" className={`grid size-5 shrink-0 place-items-center rounded-pill border-2 ${picked === p.slug ? "border-brand" : "border-line-hi"}`}>
              {picked === p.slug ? <i className="block size-2.5 rounded-pill bg-brand" /> : null}
            </span>
            <span className="min-w-0 flex-1">
              <b className="block text-lead font-semibold text-fg"><Shown text={(p.name || p.slug).replace(/\s*[—(].*$/, "")} /></b>
              <span className="block text-body text-fg-dimmer">{providerSays(p)}</span>
            </span>
            <Status p={p} heard={picked === p.slug && !typed ? heardOf(ids, listing) : undefined} />
          </button>
        ))}
      </div>
      <div className="mx-auto mt-4 flex max-w-[35rem] flex-col gap-3">
        {row?.needs_key ? <Field label="API key" type="password" mono autoComplete="off" value={key_} placeholder={row.has_key ? "a key is stored — type one to replace it" : "Paste key"} onChange={(e) => setKey(e.target.value)} /> : null}
        {custom ? <Field label="Address" mono value={url} placeholder={row?.base_url || "https://…/v1"} onChange={(e) => setUrl(e.target.value)} /> : null}
        {custom ? (
          <label className="flex items-center gap-2 text-meta text-fg-dim">
            <input type="checkbox" checked={free} onChange={(e) => setFree(e.target.checked)} />
            free — it costs nothing per call
          </label>
        ) : null}
        {/* THE NEW ADDRESS'S CARD, as Models draws it on the row: approving it here finishes the endpoint without leaving the steps. */}
        {waits || cards.length ? (
          <div ref={waitsAt} className="flex flex-col gap-3">
            {waits ? <p role="status" data-testid="address-waits" className="m-0 text-body text-fg"><Shown text={waits} /></p> : null}
            {cards.map((card) => <ApprovalCard key={card.id} row={card} onDecided={onDecided} />)}
          </div>
        ) : null}
        {bills ? <p data-testid="spend-ceiling" className="m-0 text-body text-fg-dim">{spendWords(ceiling)}</p> : null}
        {failed ? <PlainError error={failed} /> : null}
        {row && row.state === "ready" && !typed ? <Trial provider={row} ids={ids} listing={listing} model={model} setModel={setModel} trying={trying} /> : null}
        {/* NO MODEL IS A CHOICE THAT SAYS WHAT IT COSTS: with none picked and none set, the button says Skip for now and the page says what that means before the tap. */}
        {!row && !chain.length ? <p data-testid="no-model" className="m-0 text-center text-body text-fg-dim">No chat model is set yet. You can skip for now, but chat will not reply until you choose one here or in Models.</p> : null}
        {!row && chain.length ? <p data-testid="has-model" className="m-0 text-center text-body text-fg-dim">Your chats are answered by <span className="text-fg"><Shown text={modelWords(chain[0]!, rows)} /></span>. Pick a provider to change it, or continue.</p> : null}
        {skip ? <div className="text-center"><Button ghost size="xs" onClick={skip}>Skip for now</Button></div> : null}
      </div>
    </>
  );
}

/** What a model that bills you may cost, said before the first one is saved: the day's ceiling stops it, and Activity is where it is lowered (never raised past the vault's own cap). */
export const spendWords = (ceiling: number): string =>
  `A model that bills you stops at $${Number.isInteger(ceiling) ? ceiling : ceiling.toFixed(2)} a day. You can lower that in Activity.`;

export function Connect({ entries, picks, toggle, none, preset }: { entries: Entry[]; picks: string[]; toggle: (name: string) => void; none: () => void; preset: string }) {
  const held = entries.some((e) => e.installed);
  return (
    <>
      <h1 className={H1}>Connect something, or nothing</h1>
      <p className={LEAD}>{preset ? `${preset} suggests these. ` : ""}Chat, memory and web search work without any.</p>
      <div className="card mx-auto max-w-[35rem] overflow-hidden p-0" role="group" aria-label="Connectors to connect">
        {entries.map((e) => {
          const on = e.installed || picks.includes(e.name);
          return (
            <button key={e.name} type="button" role="checkbox" aria-checked={on} aria-disabled={e.installed || undefined}
              onClick={e.installed ? undefined : () => toggle(e.name)} className={`${ROW} ${e.installed ? "cursor-default" : ""}`}>
              <Tick on={on} />
              <PluginAvatar name={e.title} />
              <span className="min-w-0 flex-1">
                <b className="block text-lead font-semibold text-fg"><Shown text={e.title} /></b>
                {e.blurb ? <span className="block text-body text-fg-dimmer"><Shown text={e.blurb} /></span> : null}
              </span>
              {e.installed ? <Pill>Connected</Pill> : <TierMark tier={e.tier} />}
            </button>
          );
        })}
        <button type="button" role="checkbox" aria-checked={picks.length === 0} onClick={none} className={ROW}>
          <Tick on={picks.length === 0} />
          <span aria-hidden="true" className="grid size-8 shrink-0 place-items-center rounded-pill bg-surface-2 text-fg-dim"><Icon name="spark" size={14} /></span>
          <span className="min-w-0 flex-1">
            <b className="block text-lead font-semibold text-fg">{held ? "Add nothing else" : "Start with nothing connected"}</b>
            <span className="block text-body text-fg-dimmer">Add connectors later from the Marketplace</span>
          </span>
        </button>
      </div>
      <p className="mx-auto mt-3.5 max-w-[35rem] text-center text-body text-fg-dimmer">Each one asks you first. You see what it can reach, and it starts read-only.</p>
    </>
  );
}

function Tick({ on }: { on: boolean }) {
  return (
    <span aria-hidden="true" className={`grid size-5 shrink-0 place-items-center rounded-[0.375rem] border-2 ${on ? "border-brand bg-brand text-brand-ink" : "border-line-hi"}`}>
      {on ? <Icon name="check" size={12} /> : null}
    </span>
  );
}

/* ONE TAP SENDS EACH, so the fact is one that is true of everybody here, and one the next chat can use: a preference waits for the night's pass (`core/memory/app/prefs.py`). */
const TRY = ["What can you help me with here?", "Search the web for today’s top technology news", "Remember that I set up OpenAssist today"];

/** "Filesystem is connected." / "Filesystem and GitHub are connected.": what the owner already holds, so the last step never says nothing is connected over a plugin that is. */
const connectedWords = (titles: string[]): string => `${titles.length > 1 ? `${titles.slice(0, -1).join(", ")} and ${titles[titles.length - 1]} are` : `${titles[0]} is`} connected.`;

type Leave = (to: string, state?: { draft?: string; send?: string }) => void;

/** What a plugin started here does next: it asks for the owner's OK before it is installed. Not "a card waits": the card is filed only once its image is pulled and
 *  checked, which can be after this step is drawn. */
export const pluginsAsk = (n: number): string => `${n} connector${n === 1 ? "" : "s"} will ask for your OK in Connectors before ${n === 1 ? "it is" : "they are"} installed.`;

/** Where a mode is changed, said once after the mode's own words. */
const CHANGE_MODE = "You can change the mode in any chat.";

/** The last step's line on what runs without asking, in the mode new chats start in (`policy/manual.go`, `policy/modes.go`). The mode is named as a mode, and what it means follows. */
export function modeWords(mode: string): string {
  if (mode === "manual" || mode === "ask" || mode === "act") return `New chats start in Manual mode: it asks before every edit and command; read-only commands run. Anything that leaves this machine still asks. ${CHANGE_MODE}`;
  if (mode === "plan") return `New chats start in Plan mode: it shows a plan first, and nothing runs until you accept it. ${CHANGE_MODE}`;
  if (mode === "auto") return `New chats start in Auto mode: edits, deletes and fetched code in its sandbox run without asking. Anything that leaves this machine still asks. ${CHANGE_MODE}`;
  return `New chats start in Accept edits mode: edits and builds in its sandbox run without asking. It asks before deletes, scripts and anything that leaves this machine. ${CHANGE_MODE}`;
}

/** A model on this computer can be slow to start its first answer: said before the
 *  first question, so the wait is not a surprise. */
export const LOCAL_FIRST = "A model on this computer can take half a minute or more to start its first answer.";

/** What the last step shows before it can say Ready: the chat model, the providers and the cards that wait are read, and a read still out or one that failed never reads as a
 *  model that answers. */
export function Checking({ failed, retry }: { failed: boolean; retry: () => void }) {
  return (
    <>
      <h1 className={H1}>Almost ready.</h1>
      <div data-testid="model-unchecked" className="card mx-auto flex max-w-[35rem] flex-col items-center gap-3 p-5 text-center">
        {failed ? (
          <>
            <p role="alert" className="m-0 text-lead font-semibold text-fg">Could not check that your model can answer.</p>
            <p className="m-0 text-body text-fg-dim">Nothing is called ready until it is checked.</p>
            <Button primary onClick={retry}>Try again</Button>
          </>
        ) : <p role="status" className="m-0 text-body text-fg-dim">Checking that your model can answer…</p>}
      </div>
    </>
  );
}

/** The last step is the first chat: with a chat model set, a question typed or picked here opens a new chat that sends it (router state `send`, the press being the deliberate
 *  act). With none, or with one whose address still waits on its card, it never says Ready: it says which and leads to the fix. */
export function Ready({ name, got, connected = [], leave, model, waiting, toCard, busy = false, mode = "accept_edits", local = false }: {
  name: string; got: Started; connected?: string[]; leave: Leave;
  /** The chat chain's first member in words ("qwen2.5:7b-instruct on Ollama on this machine"), or "" when no chat model is set. */
  model: string;
  /** The provider whose address still waits for the owner's OK, so its model cannot answer; `toCard` goes back to the card. */
  waiting?: Provider; toCard: () => void;
  busy?: boolean;
  /** The mode new chats start in (`chat.mode`). */
  mode?: string;
  /** The chat model runs on this computer. */
  local?: boolean;
}) {
  const [ask, setAsk] = useState("");
  const n = got.started.length;
  const s = got.spaces;
  /* ONE SHORT LINE EACH, never one paragraph of three sentences. A space is asked for through a card, which is in Approvals: said there, not as "its card". */
  const said = [
    s.length ? `${s.length > 1 ? `${s.slice(0, -1).join(", ")} and ${s[s.length - 1]}` : s[0]} will be set up once you approve ${s.length === 1 ? "it" : "them"} in Approvals.` : "",
    n ? pluginsAsk(n) : "",
    connected.length ? connectedWords(connected) : "",
  ].filter(Boolean);
  const lines = (said.length ? said : ["Nothing connected yet."]).map((line) => <p key={line} className={`${LEAD} !mb-1.5`}>{line}</p>);
  const failed = got.failed.length ? (
    <ul aria-label="connectors that did not start" className="mx-auto mb-4 max-w-[35rem] list-none p-0">
      {got.failed.map((f) => <li key={f.title} role="alert" className="text-body text-stop">{`${f.title} did not start: ${f.why}`}</li>)}
    </ul>
  ) : null;
  const almost = <><h1 className={H1}>Almost ready{name ? `, ${name}` : ""}.</h1>{lines}{failed}</>;
  if (waiting) {
    return (
      <>
        {almost}
        <div data-testid="model-waits" className="card mx-auto flex max-w-[35rem] flex-col items-center gap-3 p-5 text-center">
          <p className="m-0 text-lead font-semibold text-fg"><Shown text={providerWord(waiting)} /> waits for you to allow its address.</p>
          <p className="m-0 text-body text-fg-dim">It cannot answer until you do.</p>
          <Button primary onClick={toCard}>Go to its card</Button>
        </div>
      </>
    );
  }
  if (!model) {
    return (
      <>
        {almost}
        <div data-testid="no-model-set" className="card mx-auto flex max-w-[35rem] flex-col items-center gap-3 p-5 text-center">
          <p className="m-0 text-lead font-semibold text-fg">No chat model is set yet.</p>
          <p className="m-0 text-body text-fg-dim">Chat cannot reply until you choose one. Go back a step, or choose one in Models.</p>
          <Link to="/models" onClick={(e) => { e.preventDefault(); leave("/models"); }}
            className="inline-flex min-h-11 items-center rounded-pill bg-brand px-4 py-2 text-ui font-semibold text-brand-ink no-underline">Choose a model in Models</Link>
        </div>
      </>
    );
  }
  const send = (words: string) => { if (words.trim()) leave("/chat", { send: words.trim() }); };
  return (
    <>
      <h1 className={H1}>Ready{name ? `, ${name}` : ""}.</h1>
      {lines}
      <p className={LEAD}>Ask your first question. <Shown text={model} /> answers it.{local ? ` ${LOCAL_FIRST}` : ""}</p>
      {failed}
      <form className="mx-auto flex max-w-[38.75rem] items-end gap-2" onSubmit={(e) => { e.preventDefault(); send(ask); }}>
        <Field className="flex-1" label="Your first question" labelHidden value={ask} placeholder="Ask anything" onChange={(e) => setAsk(e.target.value)} />
        <Button primary type="submit" busy={busy} disabled={!ask.trim()} title="type a question first">Send</Button>
      </form>
      <p className="m-0 mb-2 mt-4 text-center text-body text-fg-dimmer">Or try one of these:</p>
      <ul aria-label="things to try" className="m-0 mx-auto flex max-w-[38.75rem] list-none flex-wrap justify-center gap-2 p-0">
        {TRY.map((q) => (
          <li key={q}>
            <button type="button" disabled={busy} onClick={() => send(q)}
              className="inline-flex min-h-11 cursor-pointer items-center rounded-pill border border-line bg-surface px-3.5 py-2 text-ui text-fg hover:bg-surface-2">{q}</button>
          </li>
        ))}
      </ul>
      <div className="card mx-auto mt-6 flex max-w-[35rem] items-center gap-3.5 p-4">
        <span aria-hidden="true" className="grid size-8 shrink-0 place-items-center rounded-pill bg-brand-soft text-brand"><Icon name="security" size={14} /></span>
        <p className="m-0 text-body text-fg-dim">
          <span data-testid="asks-line">{modeWords(mode)}</span>{" "}
          <Link to="/security" onClick={(e) => { e.preventDefault(); leave("/security"); }} className="text-brand">How it works</Link>
        </p>
      </div>
    </>
  );
}
