/* `/welcome`: the first-run steps, drawn alone (no rail). What it is for, how chatty it should be, which model, which plugins, and the first chat. Each Continue does what it says:
 * the use case is remembered (`setup.preset`; Start empty until another is picked), the dial writes `assistant.proactivity` as it is chosen, and the model step enrols a provider
 * (`POST /providers/{slug}/enrol`, the key to the vault and never drawn back), lists its models (`GET /providers/{slug}/models`), sends the chosen one a test message
 * (`POST /providers/{slug}/test`) and only once it answers makes it the main chat model (`models.chain`, it first, through `PUT /settings`). Skip for now is a choice the
 * last step names. The plugins step starts a card for each space of the preset the owner does not hold (`POST /spaces/presets/{id}`) and one for each plugin picked
 * (`POST /plugins/install`): every card waits on the owner, and nothing is accepted here. The last step is the first chat: a question typed or picked there is sent in a new chat
 * (router state `send`), and it is offered only while a chat model is set. Skip, Open Today and the last step's links end the steps by writing `setup.state` done; Settings ›
 * Run setup (the button on its Setup section) sets it new and comes back here, and nothing the steps set up is deleted. The step is kept in the address (`?step=`), so a reload stays on it. */
import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";

import type { SpacePreset } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import type { Approval } from "../../kernel/lib/approvaltypes";
import { useRevision } from "../../kernel/lib/stream";
import { answered as readOk, useResource, type Resource } from "../../kernel/lib/useResource";
import { isHostCard } from "../../kernel/shell/cardWords";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Button } from "../../kernel/ui/kit";
import { Brand } from "../../kernel/shell/Brand";
import type { SettingsPayload } from "../settings/parts";
import { TZ_KEY, browserZone } from "../../kernel/lib/zone";
import { startPicks, startPreset, type Started } from "../../kernel/lib/startcards";
import { Chatty, Checking, Connect, Model, Preset, Ready, endpointToSend, type Entry, type Provider } from "./Steps";
import { forgetStep, keepHere, keptHere, keptStep, keepStep, nextChain, setHereAfter, unsetEndpoint } from "./resume";
import { modelWords, passwordRefusal, plainError, suggestModel, type Plain, type Trying } from "./Trial";

const STEPS = 5;
/** The single next step after Connect, while the address waits on its card: kept as long as the card waits, a reload included. */
const ADDRESS_WAITS = "Next, read the card below and allow this address: nothing reaches it until you do, and then its models are listed here.";
const CHECKED = "checked:";
/** Until the owner picks one, nothing is: Start empty brings no spaces and suggests no plugins. */
const EMPTY = "custom";
/** The key of the day's ceiling on models that bill you, and what it is until the owner changes it (`core/settings/store.py`). */
const CEILING_KEY = "caps.metered_budget_usd_per_day";
const CEILING_DEFAULT = 5;
/** The slug a provider's address card is filed under: `provider-endpoint:<slug>`. */
const slugOf = (card: Approval): string => String(card.trace_id ?? "").replace(/^provider-endpoint:/, "");

export default function Welcome() {
  const go = useNavigate();
  /* THE STEP LIVES IN THE ADDRESS, one-based, so a reload stays on it; a number out of range is the first step. Replaced, not pushed: the steps' own Back is the way back. */
  const [params, setParams] = useSearchParams();
  const asked0 = Number(params.get("step")) - 1;
  const step = Number.isInteger(asked0) && asked0 > 0 && asked0 < STEPS ? asked0 : 0;
  const setStep = (n: number) => { keepStep(n); setParams(n ? { step: String(n + 1) } : {}, { replace: true }); };
  /* REOPENED WITHOUT A STEP IN THE ADDRESS (the instance's own address sends a newcomer here), the steps go on from the one reached, once. */
  const resumed = useRef(false);
  useEffect(() => {
    if (resumed.current) return;
    resumed.current = true;
    const at = keptStep();
    if (!params.get("step") && at > 0 && at < STEPS) setParams({ step: String(at + 1) }, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const settings = useResource<SettingsPayload>(() => api<SettingsPayload>("/settings"), []);
  const providers = useResource<{ providers?: Provider[] }>(() => api("/providers"), []);
  const checked = useResource<Entry[]>(() => api<Entry[]>("/plugins/checked"), []);
  const presets = useResource<SpacePreset[]>(() => api<SpacePreset[]>("/spaces/presets"), []);
  const account = useResource<{ username?: string }>(() => api("/account"), []);
  /* THE CARDS THAT WAIT FOR AN ADDRESS, read as Models reads them: a new endpoint's address is approved on its card, and the card is drawn in this step. */
  const approvalsRev = useRevision("approvals");
  const pending = useResource<Approval[]>(() => api<Approval[]>("/approvals"), [approvalsRev]);
  const [provider, setProvider] = useState("");
  const [key, setKey] = useState("");
  const [url, setUrl] = useState("");
  /* Whether the endpoint you run is declared free of charge; it starts as Models' sheet starts it. */
  const [free, setFree] = useState(false);
  /* The provider whose new address this step put on a card: once it is approved and the provider answers, its models are listed without another press. */
  const waitedOn = useRef<string | null>(null);
  const [asked, setAsked] = useState<string | null>(null);
  const [typed, setTyped] = useState<string[] | null>(null);
  const [got, setGot] = useState<Started>({ started: [], spaces: [], failed: [] });
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  /* An address this press put on its card (`ADDRESS_WAITS`, and what the vault's proxy said if it was not told): news and not a failure, so it is never in the red of an error. */
  const [note, setNote] = useState<string | null>(null);
  /* The chat models these steps set this visit: a model tested later replaces them rather than leaving them behind as a fallback. */
  const [setHere, setSetHere] = useState<string[]>(keptHere);
  /* The chain as these steps first read it this visit: a model in it is the owner's, and testing it again never makes it the steps' own. */
  const before = useRef<string[] | null>(null);
  /* The model step's second half: the chosen provider's models (null while asked), why they could not be read, the one picked, and its test message. */
  const [ids, setIds] = useState<string[] | null>(null);
  const [listing, setListing] = useState<Plain | null>(null);
  /* The model step's own error, in plain words with the server's under Details. */
  const [failed, setFailed] = useState<Plain | null>(null);
  const [model, setModel] = useState("");
  const [trying, setTrying] = useState<Trying>({ at: "idle" });
  const row = settings.data?.settings.find((s) => s.key === "assistant.proactivity");
  /* AN ENDPOINT YOU RUN IS NOT A FIRST CHOICE on a new install (its address waits on a card, which takes longer than a key), so those rows come after the ones that answer,
     and the plain custom endpoint, the last resort, is last. */
  const rank = (p: Provider) => (p.slug === "custom" ? 2 : unsetEndpoint(p) ? 1 : 0);
  const rows = [...(providers.data?.providers ?? [])].sort((a, b) => rank(a) - rank(b));
  const entries = (checked.data ?? []).filter((e) => !e.installed);
  /* The use case in force: the one picked here, else the one kept from an earlier run, else Start empty. The plugins it suggests are the ones the checked list holds and the owner
     does not, ticked until the owner changes them. */
  const kept = String(settings.data?.settings.find((s) => s.key === "setup.preset")?.value ?? "");
  const list = presets.data ?? [];
  const preset = list.find((p) => p.id === (asked ?? (kept || EMPTY)));
  const suggested = (preset?.picks ?? []).map((source) => source.slice(CHECKED.length)).filter((name) => entries.some((e) => e.name === name));
  /* What step 4 lists: the use case's own plugins first, whether or not the owner already has them (one that is held is drawn as Connected, so "Documents suggests these" is
     never said over a list with its own plugin missing), then every other plugin that is not held. */
  const own = (preset?.picks ?? []).map((source) => source.slice(CHECKED.length));
  /* THE HOMELAB PACK IS NEVER OFFERED HERE unless the use case names it: those plugins need a service on your own network, and live folded in the Marketplace. */
  const listed = (checked.data ?? []).filter((e) => own.includes(e.name) || (!e.installed && !e.pack))
    .sort((a, b) => Number(own.includes(b.name)) - Number(own.includes(a.name)));
  const connected = (checked.data ?? []).filter((e) => e.installed).map((e) => e.title);
  const picks = typed ?? suggested;
  const toStart = preset?.spaces.filter((s) => !s.held) ?? [];
  /* The chat chain in force: its first member answers a new chat. Empty is no chat model, which the model step and the last step both say. */
  const chainRow = settings.data?.settings.find((s) => s.key === "models.chain");
  const chain = Array.isArray(chainRow?.value) ? (chainRow.value as unknown[]).map(String) : [];
  const chosen = rows.find((p) => p.slug === provider);
  /* THE PICKED PROVIDER'S ADDRESS WAITS ON ITS CARD, drawn in the step: nothing more to press until it is approved, and the step can go on without it. */
  const hostCards = (Array.isArray(pending.data) ? pending.data : []).filter(isHostCard);
  const cards = hostCards.filter((card) => chosen && slugOf(card) === chosen.slug);
  const waiting = cards.length > 0;
  /* A model that cannot answer yet, so the last step is not Ready: the picked provider's, or after a reload the chat model's own, while its address waits. */
  const unallowed = rows.find((p) => p.state !== "ready" && (p.slug === provider || chain[0]?.startsWith(`${p.slug}/`)) && hostCards.some((card) => slugOf(card) === p.slug));
  /* THE LAST STEP SAYS READY ONLY ONCE IT HAS READ WHAT IT SAYS IT FROM: the chat model, the providers and the cards. After a reload these arrive in any order, and one still out (or failed)
     would leave `unallowed` empty, which reads as a model that answers; a read that failed is not an answer either. */
  const reads: Resource<unknown>[] = [settings, providers, pending];
  const unchecked = reads.some((r) => !readOk(r)) ? reads : null;
  /* Once, when the settings are first read: the chain as it then stands. */
  useEffect(() => { if (before.current === null && settings.data) before.current = chain; }, [settings.data]); // eslint-disable-line react-hooks/exhaustive-deps

  const save = (k: string, value: unknown) => api("/settings", { method: "PUT", body: { values: { [k]: value } } }).then(() => settings.reload());
  /* THE TIME ZONE IS TAKEN FROM THIS BROWSER, ONCE, WHEN THE OWNER HAS CHOSEN NONE: a task made for "7:30" must run at the owner's 7:30, and a new install keeps UTC (or the host's zone, which
     is a server's on a remote install) until someone finds the setting. An owner who picked a zone keeps it (`source` is "set"); one this browser cannot name, or the server does not know, is left. */
  const zoneRow = settings.data?.settings.find((s) => s.key === TZ_KEY);
  const [zone, setZone] = useState<string | null>(null);
  const zoneTried = useRef(false);
  useEffect(() => {
    if (zoneTried.current || !zoneRow) return;
    zoneTried.current = true;
    const here = browserZone();
    if (zoneRow.source === "set" || !here || !zoneRow.choices.includes(here)) return;
    save(TZ_KEY, here).then(() => setZone(here), () => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [zoneRow]);
  /* Ending the steps is a write that can fail; the owner is told, and stays, rather than leaving with the steps still new. */
  const leave = (to = "/today", state?: { draft?: string; send?: string }) => {
    setBusy(true);
    setSaid(null);
    save("setup.state", "done")
      .then(() => { forgetStep(); go(to, state ? { state } : undefined); })
      .catch((e: unknown) => setSaid(`Not finished: ${errorText(e)}`))
      .finally(() => setBusy(false));
  };

  /* What the provider says it can run, and the model the step suggests from it. Asked when a provider that answers is picked, and again after it is connected. */
  const listModels = (p: Provider) => {
    setIds(null);
    setListing(null);
    setTrying({ at: "idle" });
    return api<{ models?: { id: string }[] }>(`/providers/${encodeURIComponent(p.slug)}/models`)
      .then((r) => {
        const got = (r.models ?? []).map((m) => String(m.id)).filter(Boolean);
        setIds(got);
        const [slug, inUse] = chain[0] ? [chain[0].slice(0, chain[0].indexOf("/")), chain[0].slice(chain[0].indexOf("/") + 1)] : ["", ""];
        setModel(suggestModel(got, p, slug === p.slug ? inUse : undefined));
      })
      .catch((e: unknown) => { setIds([]); setListing(plainError(e, p)); });
  };
  /* THE ADDRESS WAS APPROVED ON ITS CARD: the card is gone and the provider is ready, and its models are asked for, as if Connect had been pressed. An endpoint that was ready already
     (its address or its free tick changed) stays ready, so what runs this is the card going, never the state alone; and nothing is asked while the card still waits. */
  useEffect(() => {
    if (!chosen || waitedOn.current !== chosen.slug || chosen.state !== "ready" || waiting) return;
    waitedOn.current = null;
    setNote(null);
    void listModels(chosen);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chosen?.slug, chosen?.state, waiting]);
  const pickProvider = (slug: string) => {
    setProvider(slug);
    setKey("");
    setSaid(null);
    setNote(null);
    setFailed(null);
    setIds(null);
    setListing(null);
    setModel("");
    setTrying({ at: "idle" });
    setUrl("");
    waitedOn.current = hostCards.some((card) => slugOf(card) === slug) ? slug : null;
    const p = rows.find((r) => r.slug === slug);
    /* THE TICK STARTS AS THE OWNER LAST APPROVED IT, as Models' sheet does: an address granted as billing is not shown as free, and one never granted starts unticked. */
    setFree(Boolean(p?.granted?.free));
    if (p?.state === "ready") void listModels(p);
  };
  /* A RELOAD WHILE AN ADDRESS WAITS comes back to its card: with nothing picked yet, the provider whose card waits is picked, once. */
  const broughtBack = useRef(false);
  useEffect(() => {
    if (broughtBack.current || step !== 2 || !pending.data || !providers.data) return;
    broughtBack.current = true;
    const held = provider ? undefined : rows.find((p) => hostCards.some((card) => slugOf(card) === p.slug));
    if (held) pickProvider(held.slug);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step, pending.data, providers.data]);
  /* Something typed is something to enrol: a key, or a custom endpoint's address that is not the one it has, or the free tick moved off what its address was approved with (the address in
     force goes with it, through a card). Nothing typed on a provider that is not ready says what it waits for. */
  const enrol = () => {
    if (!chosen) return Promise.resolve();
    const body: Record<string, unknown> = {};
    const change = endpointToSend(chosen, url, free, waiting);
    if (change) { body.base_url = change.base_url; body.free = change.free; }
    if (key.trim()) body.key = key.trim();
    if (!Object.keys(body).length) {
      if (chosen.state === "ready") return listModels(chosen);
      return Promise.reject(new Error(chosen.needs_key ? "Paste the API key first, or choose another." : "Type the endpoint's address first, or choose another."));
    }
    return api<{ approval?: unknown; note?: string; proxy?: string }>(`/providers/${encodeURIComponent(chosen.slug)}/enrol`, { method: "POST", body })
      .then(async (r) => {
        setKey("");
        setUrl("");
        providers.reload();
        /* A new address waits for the owner's OK on its card, so there is nothing to list yet: the step says so, and Skip for now stays open. What the old address
           answered is about an address that is gone, so it goes. */
        if (r.approval || (body.base_url && chosen.state !== "ready")) {
          setListing(null);
          setIds(null);
          waitedOn.current = chosen.slug;
          pending.reload();
          /* A card that was waiting already may not carry what was just asked (the free tick): the server says what it does carry. */
          setNote(r.approval ? [ADDRESS_WAITS, r.proxy].filter(Boolean).join(" ") : r.note ?? ADDRESS_WAITS);
          return;
        }
        await listModels(chosen);
      });
  };
  /* ONE TEST MESSAGE, THEN THE CHAIN: the model becomes the main chat model only once it has answered, put first and the rest of the chain kept behind it. */
  const tryModel = () => {
    if (!chosen || !model) return Promise.resolve();
    setTrying({ at: "asking" });
    const member = `${chosen.slug}/${model}`;
    const test = `/providers/${encodeURIComponent(chosen.slug)}/test`;
    return api<{ said?: string; model?: string; window_short?: string | null }>(test, { method: "POST", body: { model } })
      .then(async (r) => {
        /* THE SECOND QUESTION, a call of its own so each keeps the client's wait: whether the model returns a call when offered one tool that does nothing. Nothing runs and no card
           is filed (`core/inference/probe.py`). A failed ask is "could not check" (null), never "cannot". */
        const tools = await api<{ tools?: boolean | null }>(test, { method: "POST", body: { model, tools: true } }).then((t) => (typeof t.tools === "boolean" ? t.tools : null), () => null);
        const most = typeof chainRow?.maximum === "number" ? chainRow.maximum : null;
        const next = nextChain(member, chain, setHere, most);
        return save("models.chain", next).then(
          () => { setSetHere((was) => { const now = setHereAfter(member, was, before.current ?? []); keepHere(now); return now; }); setTrying({ at: "answered", reply: String(r.said ?? "").trim(), model, short: r.window_short ?? null, tools }); },
          (e: unknown) => setTrying({ at: "failed", why: passwordRefusal(e) ?? { line: "It answered, but it could not be set as your chat model.", details: errorText(e) } }));
      }, (e: unknown) => {
        const plain = plainError(e, chosen);
        setTrying({ at: "failed", why: { ...plain, line: `The test message got no reply. ${plain.line}` } });
      });
  };
  /* What the model step's button does now, and says. */
  const answered = trying.at === "answered";
  const later = Boolean(chosen && chosen.state !== "ready" && waiting);
  const modelAct: { label: string; run: () => Promise<unknown> } =
    !chosen || answered || later ? { label: later || (!chosen && !chain.length) ? "Skip for now" : "Continue", run: () => Promise.resolve(setStep(3)) }
    : key.trim() || chosen.state !== "ready" || endpointToSend(chosen, url, free, waiting) ? { label: "Connect", run: enrol }
    : ids === null ? { label: "Connect", run: () => listModels(chosen) }
    : !ids.length ? { label: "Check again", run: () => listModels(chosen) }
    : { label: trying.at === "failed" ? "Try again" : "Send a test message", run: tryModel };
  /* The preset's spaces and every pick are started; one that does not start is named on the last step and does not stop the others. */
  const install = async () => setGot(preset ? await startPreset(preset, picks, entries) : await startPicks(picks, entries));
  const next = () => {
    setBusy(true);
    setSaid(null);
    setNote(null);
    if (step === 2) {
      setFailed(null);
      modelAct.run().catch((e: unknown) => setFailed(plainError(e, chosen))).finally(() => setBusy(false));
      return;
    }
    (step === 0 ? (preset ? save("setup.preset", preset.id) : Promise.resolve()) : step === 3 ? install() : Promise.resolve())
      .then(() => setStep(step + 1))
      .catch((e: unknown) => setSaid(errorText(e)))
      .finally(() => setBusy(false));
  };

  const ceiling = Number(settings.data?.settings.find((s) => s.key === CEILING_KEY)?.value ?? CEILING_DEFAULT);
  const label = step === STEPS - 1 ? "Open Today" : step === 2 ? modelAct.label : step === 3 ? (picks.length ? `Set up ${picks.length} connector${picks.length === 1 ? "" : "s"}` : toStart.length ? "Continue" : "Continue with nothing") : "Continue";
  return (
    <div className="grid min-h-full place-items-center px-4 py-8">
      <div className={`w-full ${step === 0 ? "max-w-[56.25rem]" : "max-w-[47.5rem]"}`}>
        <div className="flex justify-center pb-6 text-lead"><Brand plain /></div>
        <p className="sr-only" aria-live="polite">{`Step ${step + 1} of ${STEPS}`}</p>
        {step === 0 ? (
          presets.error ? <p role="alert" className="m-0 text-center text-body text-stop">The use cases could not be read, so they are not drawn. You can choose one later in Settings.</p>
            : <Preset presets={presets.data ? list : null} picked={preset?.id ?? ""} pick={(id) => { setAsked(id); setTyped(null); }} />
        ) : null}
        {step === 1 ? <Chatty row={row} save={save} /> : null}
        {step === 2 ? (
          <Model rows={rows} picked={provider} pick={pickProvider} failed={failed} key_={key} setKey={setKey} url={url} setUrl={setUrl} chain={chain}
            free={free} setFree={setFree} cards={cards} waits={note ?? (waiting ? ADDRESS_WAITS : null)} onDecided={(_verb, answered) => {
              /* THE CARD IS DECIDED WHEN THE SERVER SAYS SO, not when the tap's POST starts: reading the providers before then finds the address still unapproved. A POST that failed decided nothing, and the card says so. */
              answered.then(() => { setNote(null); pending.reload(); providers.reload(); }, () => undefined);
            }} ceiling={Number.isFinite(ceiling) ? ceiling : CEILING_DEFAULT}
            ids={ids} listing={listing} model={model} setModel={(id) => { setModel(id); setTrying({ at: "idle" }); }} trying={trying}
            skip={chosen && !answered && !later ? () => { setSaid(null); setNote(null); setStep(3); } : undefined} />
        ) : null}
        {step === 3 ? (
          <Connect entries={listed} picks={picks} preset={preset && preset.id !== EMPTY && own.length ? preset.name : ""} none={() => setTyped([])}
            toggle={(name) => setTyped((now) => { const was = now ?? suggested; return was.includes(name) ? was.filter((n) => n !== name) : [...was, name]; })} />
        ) : null}
        {step === 4 && unchecked ? <Checking failed={unchecked.some((r) => r.error)} retry={() => unchecked.forEach((r) => r.error && r.reload())} /> : null}
        {step === 4 && !unchecked ? <Ready name={account.data?.username ?? ""} got={got} connected={connected} leave={leave} model={chain[0] ? modelWords(chain[0], rows) : ""} waiting={unallowed} toCard={() => { if (unallowed && unallowed.slug !== provider) pickProvider(unallowed.slug); setStep(2); }} busy={busy}
          mode={String(settings.data?.settings.find((s) => s.key === "chat.mode")?.value ?? "accept_edits")} local={Boolean(chain[0] && rows.find((p) => p.slug === chain[0]!.slice(0, chain[0]!.indexOf("/")))?.on_machine)} /> : null}
        <div className="text-center"><Said text={said} bad /></div>
        {step === 0 && zone ? <p data-testid="zone-line" className="m-0 mt-4 text-center text-body text-fg-dimmer">{`Times follow ${zone}, this browser's time zone. Change it in Settings › You.`}</p> : null}
        {/* THE STEP'S BUTTON STAYS IN VIEW AT EVERY WIDTH: the providers, a listed model and its test line push it below the fold of a phone and of a
            768px-high desktop alike, so the row sticks to the bottom (`e2e/first-run.spec.ts` measures it at 1366x768). */}
        <div data-testid="steps-foot" className="sticky bottom-0 z-10 -mx-4 mt-8 flex flex-wrap items-center justify-between gap-3 bg-bg px-4 py-3">
          {step ? <Button ghost disabled={busy} title={busy ? "working" : undefined} onClick={() => { setSaid(null); setNote(null); setFailed(null); setStep(step - 1); }}>Back</Button> : <Button ghost disabled={busy} title={busy ? "working" : undefined} onClick={() => leave()}>Skip</Button>}
          <div aria-hidden="true" className="flex gap-1.5">
            {Array.from({ length: STEPS }, (_, i) => <i key={i} className={`block h-[0.4375rem] rounded-pill transition-[width,background-color] ${i === step ? "w-5 bg-brand" : "w-[0.4375rem] bg-line-hi"}`} />)}
          </div>
          {/* A step's Continue waits for its choices to be drawn: a tap before them would move on past a question nobody saw. */}
          <Button primary={step === 2 ? !later : step !== STEPS - 1 || !chain.length} ghost={step === 2 ? later : step === STEPS - 1 && chain.length > 0} busy={busy}
            disabled={(step === 0 && !presets.data && !presets.error) || (step === 1 && !settings.data && !settings.error)}
            onClick={step === STEPS - 1 ? () => leave() : next}>{label}</Button>
        </div>
        <p className="mt-4 text-center text-body text-fg-dimmer">You can run these steps again from Settings → Run setup.</p>
      </div>
    </div>
  );
}
