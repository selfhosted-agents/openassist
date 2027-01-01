/* Settings — the levers you go looking for on purpose, as the prototype's (v3) one page: You, Appearance, Assistant, Safety, Notifications, and Setup and data, with a link to
 * each section and one to each of the three pages behind it (Privacy and asking, Data, Use from other apps). Every row is read live:
 *
 *   You               the signed-in account, the way to the persona, the time zone (`assistant.tz`) and Sign out
 *   Appearance        the saved theme, text size and motion (`/ui/layout`), and the way to Brand
 *   Assistant         the model new chats start on (the model menu: the first of the chain), the mode they start in (`chat.mode`), background tasks at once (`subagents.slots`), Models and providers, Memory, Tasks, Spaces, the Proactivity dial (`assistant.proactivity`), Usage
 *   Safety            how it keeps you safe, the Vault, the things you've allowed, when to ask me, Limits, the model for the second safety check (`models.reviewer`, the model menu), the single-key switch (kept in this browser)
 *   Notifications     Push as a switch row (on while a topic is set), and the chat channels the owner talks to it from (`Channels.tsx`, Discord)
 *   Setup and data    the starter setup in force and Switch starter setup (`setup.preset`, `/spaces/presets`), Run setup again, the account and connected accounts, Data, and Use from other apps
 *
 * ONE HOME PER PAGE: Memory, the Vault and Models are pages of Settings, reached from a row here (Models also from the model menu's "Manage models…"); the Map, Activity, Trace, Audit and
 * Agents are Advanced's. A section is an address (`/settings/appearance`): the page opens scrolled to it, and a side link replaces the address, jumps with no motion and moves focus to the
 * section, so Tab goes on from there. The link of the section in the address is `aria-current`. THREE PAGES sit behind the long one: `/settings/privacy` (when to ask me, the things you've
 * allowed, and behind Advanced each plugin's risk level and isolation), `/settings/data` (export, backup, restore and retention) and `/settings/apps` (the address and tokens other
 * apps use); the account, the password and connected accounts are `/settings/security`'s. `/settings/advanced` was all of them on one page, and an address under it lands on the
 * page that holds what it named (`#levers` on the levers). A place on a page is an address too (`/settings/data#backup`): the element with the id `set-backup`. A lever the registry
 * does not declare is not drawn: the registry, not this file, says what exists (`GET /settings`). Nothing here is drawn that is not built.
 */
import { useEffect, useRef, useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";

import type { PolicyBound } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { buildWords } from "../../kernel/lib/format";
import { setSingleKeys, useSingleKeys } from "../../kernel/lib/singlekeys";
import { useResource } from "../../kernel/lib/useResource";
import { memberSlug, REVIEWER_AUTO, reviewerPlace, reviewerWords } from "../../kernel/lib/words";
import { AUTO_MODEL, useModelChoices } from "../../kernel/lib/modelchoice";
import { Toggle } from "../../kernel/ui/Field";
import { ModelMenu } from "../../kernel/ui/ModelMenu";
import { errorText, notSaved } from "../../kernel/ui/feedback";
import { Icon, type IconName } from "../../kernel/ui/Icon";
import { ScrollNav } from "../../kernel/ui/ScrollNav";
import { SetUpOnComputer } from "../../kernel/ui/SetUpOnComputer";
import { Button, Page } from "../../kernel/ui/kit";
import { Loaded } from "../../kernel/ui/State";
import { Toast } from "../../kernel/ui/Toast";
import { anchored, useAnchor } from "../../kernel/lib/anchor";
import Appearance from "./Appearance";
import Apps from "./Apps";
import { Channels } from "./Channels";
import DataSettings from "./DataSettings";
import Health from "./Health";
import { Group, Item, Label, Section, SwitchRow, type Save, type Setting, type SettingsPayload } from "./parts";
import { Proactivity } from "../../kernel/ui/Proactivity";
import Privacy from "./Privacy";
import { useSave } from "./saved";
import Security from "./Security";
import { Setup } from "./Setup";
import { DefaultModeItem, SlotsItem } from "./AssistantLevers";
import { SignOutItem, TimezoneItem } from "./You";
import { TZ_KEY } from "../../kernel/lib/zone";

/* A TAB IS 32px TO LOOK AT AND 44 TO TOUCH on a phone: the link is the 44px box and the lit or hovered pill is drawn 32 high behind the words, so the strip looks as it did. */
const TAB = "relative isolate whitespace-nowrap px-2.5 py-1.5 text-ui font-medium text-fg-dim no-underline before:absolute before:inset-x-0 before:inset-y-0 before:-z-10 before:rounded-sm before:content-[''] "
  + "max-nav:flex max-nav:min-h-11 max-nav:items-center max-nav:py-0 max-nav:before:inset-y-1.5 hover:text-fg hover:before:bg-surface-3 active:before:bg-surface-3 "
  + "aria-[current=true]:text-fg aria-[current=true]:before:bg-surface aria-[current=true]:before:shadow-rest";
const SECTIONS = [
  { id: "general", label: "You" },
  { id: "appearance", label: "Appearance" },
  { id: "assistant", label: "Assistant" },
  { id: "safety", label: "Safety" },
  { id: "notifications", label: "Notifications" },
  { id: "setup", label: "Setup and data" },
];
/** The pages behind the long one, each its own address (`/settings/<id>`). */
const PAGES = [
  { id: "privacy", label: "Privacy and asking" },
  { id: "data", label: "Data" },
  { id: "apps", label: "Use from other apps" },
  { id: "health", label: "Health" },
];
/** `/settings/advanced` was the three pages above on one page: an address under it lands on the page that holds what it named. */
const ADVANCED_WAS: Record<string, string> = {
  levers: "/settings/privacy#levers", grants: "/settings/privacy#grants", tiers: "/settings/privacy#advanced",
  /* Start clean is in each chat's menu now, not in Settings: an old link to it opens the chats. */
  "start-clean": "/chat",
  data: "/settings/data", endpoint: "/settings/apps#endpoint", tokens: "/settings/apps#tokens",
};
/** The panels this page had before it was this one, each landing on what holds what it showed. */
const WAS: Record<string, string> = { "use-case": "/settings", keyboard: "/settings/safety", approvals: "/settings/safety", proactivity: "/settings/assistant", channels: "/settings/notifications",
                                      more: "/settings/setup", access: "/settings/security" };

/** Scroll a section to the top; with `focus`, the reader asked for it, so focus goes there too (a section is `tabIndex={-1}`). */
const jump = (id: string, focus?: boolean) => {
  const at = document.getElementById(`set-${id}`);
  at?.scrollIntoView?.({ block: "start" });
  if (focus) at?.focus({ preventScroll: true });
};
/** The reader taking over the scroll, and how long the page holds a section at the top if they do not. */
const TAKEOVER = ["wheel", "touchstart", "keydown", "pointerdown"];
const HOLD_MS = 4000;

/* The pages of this door are read off the address and not routed by `<Routes>`, so the page draws the same wherever it is mounted: `/settings/privacy`, `/settings/data`,
   `/settings/apps`, `/settings/security` (`/settings/security/<agent>` is an old address of an Advanced page), `/settings/advanced` (moved to the three, below) and the one long
   page for everything else. */
export default function Settings() {
  const [first = ""] = useLocation().pathname.replace(/^\/settings\/?/, "").split("/");
  return first === "privacy" ? <Privacy /> : first === "data" ? <DataSettings /> : first === "apps" ? <Apps /> : first === "health" ? <Health />
    : first === "advanced" ? <AdvancedMoved /> : first === "security" ? <SecurityRoom /> : <SettingsRoom />;
}

/** The old "More settings": the address it was asked at, with or without a `#place`, goes to the page that holds that place now (the levers when it names nothing). */
function AdvancedMoved() {
  const { hash } = useLocation();
  return <Navigate to={ADVANCED_WAS[hash.replace(/^#/, "")] ?? "/settings/privacy"} replace />;
}

type Account = { username: string };

/** The account, the password, the push topic and connected accounts. */
function SecurityRoom() {
  const settings = useResource<SettingsPayload>(() => api<SettingsPayload>("/settings"), []);
  const [agent] = useLocation().pathname.replace(/^\/settings\/security\/?/, "").split("/");
  const byKey = new Map((settings.data?.settings || []).map((s) => [s.key, s]));
  const save: Save = (key, value) => api("/settings", { method: "PUT", body: { values: { [key]: value } } }).then(() => settings.reload());
  useAnchor(Boolean(settings.data));
  /* An agent's page is Advanced's (`/advanced/agents/<name>`); an old address for it lands there. */
  if (agent) return <Navigate to={`/advanced/agents/${agent}`} replace />;
  return (
    <Page title="Security">
      <div className="max-w-[var(--measure)]">
        <Loaded resource={settings} skeleton={6}>{() => <Security byKey={byKey} save={save} />}</Loaded>
      </div>
    </Page>
  );
}

/** A row that goes to another page: the title, a line under it, and a chevron. */
function LinkRow({ id, to, icon, title, desc }: { id?: string; to: string; icon: IconName; title: string; desc?: string }) {
  return (
    <li id={id} className="scroll-mt-6 border-t border-line first:border-t-0">
      <Link to={to} className="flex min-h-14 items-center gap-3 px-4 py-3 text-fg no-underline hover:bg-surface-2">
        <span aria-hidden="true" className="grid size-9 shrink-0 place-items-center rounded-m bg-surface-3 text-fg-dim"><Icon name={icon} size={18} /></span>
        <span className="min-w-0 flex-1">
          <span className="block text-lead font-semibold">{title}</span>
          {desc ? <span className="block text-body text-fg-dim">{desc}</span> : null}
        </span>
        <Icon name="chevron-right" size={16} className="text-fg-dimmer" />
      </Link>
    </li>
  );
}

/** Push as the prototype draws it, one switch row. It is ON while an ntfy topic is set, and the words say what is pushed (criticals and chain breaks: the rest the prototype lists is
 *  not built). Off clears the topic (an Undo puts it back); on with no topic goes to Security, where a topic is typed. The topic lives on the policy volume, so this is the same
 *  write the Security field makes, and nothing the agent can reach. */
function PushRow({ topic, save }: { topic: string; save: Save }) {
  const go = useNavigate();
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ text: string; bad?: boolean; undo?: string } | null>(null);
  const on = topic !== "";
  const flip = () => {
    if (!on) { go("/settings/security"); return; }
    setBusy(true);
    setSaid(null);
    save("ntfy.topic", "")
      .then(() => setSaid({ text: "Phone alerts are off.", undo: topic }))
      .catch((e: unknown) => setSaid({ text: `Not switched off: ${errorText(e)}`, bad: true }))
      .finally(() => setBusy(false));
  };
  const undo = (was: string) => {
    setSaid(null);
    save("ntfy.topic", was).catch((e: unknown) => setSaid({ text: `Not put back: ${errorText(e)}`, bad: true }));
  };
  return (
    <>
      <SwitchRow title="Phone alerts (ntfy)" on={on} busy={busy} onToggle={flip} testId="push-switch"
        desc={on ? `topic ${topic} · criticals and chain breaks` : "No topic set: nothing is pushed. Switching on opens Security, where the topic is typed."} />
      {said ? (said.bad
        ? <li className="list-none px-4 pb-3"><p role="alert" className="m-0 text-meta text-stop">{said.text}</p></li>
        : <li role="presentation" className="list-none"><Toast message={said.text} onGone={() => setSaid(null)} action={said.undo ? { label: "Undo", run: () => undo(said.undo!) } : undefined} /></li>) : null}
    </>
  );
}

/** THE MAIN MODEL, by the name the Models page gives it: the first of the chain (`models.chain`), which a new chat on Auto asks first. One setting had three names;
 *  it is "Main model" here and on Models, and Auto in a chat's menu is said as following it (`autoWords`). A pick MOVES that model to the top of the order and keeps the rest of it, and the
 *  row says so before and after. The menu has no Auto here: Auto is what a chat does with this order, not a value this row could take (it was offered and did nothing). Each chat can still
 *  pick its own from the menu by its message box; the order, the keys and the providers are one tap behind "Manage models…". */
export const MAIN_MODEL = { title: "Main model", menu: "Main model",
  desc: "New chats ask it first, then your fallbacks in order. Picking one moves it to the top of your model order. A chat can pick its own by the message box.",
  moved: (name: string): string => `Moved ${name} to the top of your model order.` } as const;

function DefaultModel({ chain, save }: { chain: Setting | undefined; save: Save }) {
  const choices = useModelChoices();
  const [said, setSaid] = useState<string | null>(null);
  const order = Array.isArray(chain?.value) ? (chain!.value as string[]) : [];
  const first = order[0] ?? null;
  /* THE MODEL THAT ANSWERS, not only the first choice: a first choice whose last try failed is asked again but is not the one that answers, so the label names the one that does and
     the note under it says why (`GET /models/chain`). With nothing answering it names the first choice and says so. */
  const health = choices.chain.data;
  const answering = first && health?.answers_now && health.answers_now !== first ? health.answers_now_label ?? null : null;
  const pick = (id: string) => {
    if (id === first) return;
    setSaid(null);
    /* The page's toast says what happened, with Undo to put the order back (`useSave`). */
    save("models.chain", [id, ...order.filter((m) => m !== id)], MAIN_MODEL.moved(memberSlug(id)[1])).catch((e: unknown) => setSaid(notSaved(e)));
  };
  const below = said ? <p role="alert" className="m-0 mt-1 text-meta text-stop">{said}</p>
    : first && health?.note && health.answers_now !== first ? <p className="m-0 mt-1 text-meta text-fg-dim">{health.note}</p> : undefined;
  return (
    <Item id="set-default-model" title={MAIN_MODEL.title} desc={MAIN_MODEL.desc} below={below}>
      <ModelMenu noAuto value={first ?? ""} onChange={pick} models={choices.models.data?.data ?? []} chain={health}
        label={answering ?? (first ? memberSlug(first)[1] : "Pick a model")} title={MAIN_MODEL.menu} />
    </Item>
  );
}

/** The model for the second safety check: the second, smaller model that reads a card's call before the owner does and says concur or challenge (`models.reviewer`,
 *  `core/security/reviewer.py`). It only advises, so a card still waits for the owner. Auto is the lever's `chain`; what each choice means is `reviewerWords`', which Models › Utility says too. */
function ReviewerModel({ lever, save }: { lever: Setting | undefined; save: Save }) {
  const choices = useModelChoices();
  const [said, setSaid] = useState<string | null>(null);
  if (!lever) return null;
  const value = typeof lever.value === "string" && lever.value !== REVIEWER_AUTO ? lever.value : AUTO_MODEL;
  /* THE SENTENCE MODELS › UTILITY SAYS TOO, from the same lever (`kernel/lib/reviewerWords`). */
  const where = reviewerWords(reviewerPlace(lever.value, choices.models.data?.data ?? [])).safety;
  const pick = (id: string) => {
    if (id === value) return;
    setSaid(null);
    save(lever.key, id === AUTO_MODEL ? REVIEWER_AUTO : id).catch((e: unknown) => setSaid(notSaved(e)));
  };
  return (
    <Item id="set-reviewer" title="Model for the second safety check" desc={where} below={said ? <p role="alert" className="m-0 mt-1 text-meta text-stop">{said}</p> : undefined}>
      <ModelMenu value={value} onChange={pick} models={choices.models.data?.data ?? []} chain={choices.chain.data}
        label={value === AUTO_MODEL ? "Auto" : memberSlug(value)[1]} title="The model for the second safety check" />
    </Item>
  );
}

/** THE LIMIT THAT ENDS AN "ALLOW FOR THIS TASK" in a chat: `run_grant_ttl_secs`, the bound the sentinel's `RunGrantTTL` enforces. Its value is read from the same `GET /policy`
 *  row the Limits page draws, so this sentence and that row cannot disagree. */
export const RUN_GRANT_KEY = "run_grant_ttl_secs";

/** How long each "Allow" lasts, in one sentence: in a chat the grant is held to the answer it was given in, and to the bound at most (`most`, as Limits says it; left out while unread). A
 *  background task's (a helper's) is the sentinel's `grantLifetime` too: it lasts until the task ends, and the bound is not its own, so no number is said for it. */
export const allowLastsWords = (most?: string | null): string =>
  `“Allow once” is that one call. In a chat, “Allow for this task” lasts until this answer ends${most ? `, and ${most} at most` : ""}; in a background task, until the task ends. ` +
  "“Always” only on tool switches, never on private data or purchases.";

function AllowLasts() {
  const policy = useResource<{ bounds: PolicyBound[] }>(() => api<{ bounds: PolicyBound[] }>("/policy"), []);
  const most = policy.data?.bounds?.find((b) => b.key === RUN_GRANT_KEY)?.display;
  return <LinkRow id="set-allow-lasts" to="/limits" icon="sliders" title="How long an “Allow” lasts" desc={allowLastsWords(most)} />;
}

function Version() {
  const health = useResource<{ version?: string }>(() => api("/health"), []);
  return <>{`OpenAssist${health.data?.version ? ` ${buildWords(health.data.version)}` : ""}`}</>;
}

function SettingsRoom() {
  const settings = useResource<SettingsPayload>(() => api<SettingsPayload>("/settings"), []);
  const prefs = useResource<Record<string, unknown>>(() => api("/ui/layout"), []);
  const account = useResource<Account>(() => api<Account>("/account"), []);
  const singles = useSingleKeys();
  const { pathname, hash } = useLocation();
  const tail = pathname.replace(/^\/settings\/?/, "").split("/")[0] ?? "";
  const section = SECTIONS.some((s) => s.id === tail) ? tail : "";
  const ready = Boolean(settings.data);
  const body = useRef<HTMLDivElement>(null);
  /* Going back to a section jumps to it. What sits above a section arrives after the page does and would push it down: hold it at the top until the reader scrolls, or for a few
     seconds. */
  useEffect(() => {
    if (!ready || (!section && !hash)) return;
    /* `/settings/general#timezone`: a row of the section is what is held at the top. */
    const at = (): void => {
      const row = hash ? anchored(hash) : null;
      if (row) row.scrollIntoView?.({ block: "start" }); else if (section) jump(section);
    };
    at();
    if (!body.current || typeof ResizeObserver === "undefined") return;
    const hold = new ResizeObserver(at);
    hold.observe(body.current);
    const release = () => hold.disconnect();
    const end = setTimeout(release, HOLD_MS);
    TAKEOVER.forEach((type) => window.addEventListener(type, release, { once: true, passive: true }));
    return () => { clearTimeout(end); release(); TAKEOVER.forEach((type) => window.removeEventListener(type, release)); };
  }, [ready, section, hash]);
  const byKey = new Map((settings.data?.settings || []).map((s) => [s.key, s]));
  const { save, toast } = useSave(settings.reload, byKey);
  if (WAS[tail]) return <Navigate to={WAS[tail]} replace />;
  const proactivity = byKey.get("assistant.proactivity");
  const topic = String(byKey.get("ntfy.topic")?.value ?? "");
  const name = account.data?.username ?? "";
  return (
    <Page title="Settings">
      <div className="grid grid-cols-[12rem_minmax(0,1fr)] items-start gap-8 max-nav:grid-cols-1 max-nav:gap-5">
        <ScrollNav label="settings sections"
          className="sticky top-6 grid gap-px max-nav:static max-nav:-my-1.5 max-nav:flex max-nav:gap-1 max-nav:overflow-x-auto max-nav:overflow-y-hidden">
          {SECTIONS.map((s) => (
            <Link key={s.id} to={`/settings/${s.id}`} replace onClick={() => jump(s.id, true)}
              aria-current={s.id === section ? "true" : undefined}
              className={TAB}>
              {s.label}
            </Link>
          ))}
          {PAGES.map((p) => <Link key={p.id} to={`/settings/${p.id}`} className={TAB}>{p.label}</Link>)}
        </ScrollNav>
        <div ref={body} className="min-w-0 max-w-[var(--measure)]">
          <SetUpOnComputer className="mb-6" to="/models" what="Model setup, keys and the vault, and backup are long forms." />
          <Loaded resource={settings} skeleton={8}>
            {() => (
              <div data-testid="settings">
                <Section id="general" title="You">
                  <Group label="you">
                    <Item title={account.error ? "Account" : name || "…"} desc={account.error ? undefined : "You. The only account on this machine, with no email or profile on file."}
                      below={account.error ? <p role="alert" className="m-0 text-meta text-stop">{account.error}</p> : undefined}>
                      <Button to="/memory/persona">Persona</Button>
                    </Item>
                    {byKey.get(TZ_KEY) ? <TimezoneItem row={byKey.get(TZ_KEY)!} save={save} /> : null}
                    <SignOutItem />
                  </Group>
                </Section>
                <Section id="appearance" title="Appearance">
                  <Appearance prefs={prefs} />
                  <div className="mt-3"><Group label="brand"><LinkRow to="/brand" icon="spark" title="Brand" desc="The mark, its states and the safety colours" /></Group></div>
                </Section>
                <Section id="assistant" title="Assistant">
                  <Group label="assistant">
                    <DefaultModel chain={byKey.get("models.chain")} save={save} />
                    {byKey.get("chat.mode") ? <DefaultModeItem row={byKey.get("chat.mode")!} save={save} /> : null}
                    {byKey.get("subagents.slots") ? <SlotsItem row={byKey.get("subagents.slots")!} save={save} /> : null}
                    <LinkRow to="/models" icon="sliders" title="Models and providers" desc="Which models it can use, in what order, and the keys behind them" />
                    <LinkRow to="/memory" icon="memory" title="Memory" desc="What it knows, and what the overnight tidy-up changed" />
                    <LinkRow to="/tasks" icon="tasks" title="Tasks" desc="What runs without you, and when" />
                    <LinkRow to="/spaces" icon="spaces" title="Spaces" desc="A page for one part of your life, from the connectors you have" />
                    <LinkRow to="/activity/usage" icon="chart" title="Usage" desc="What it cost, and how much was reused from before" />
                  </Group>
                  {proactivity ? (
                    <div id="set-proactivity" className="scroll-mt-6">
                      <Label>Proactivity</Label>
                      <Proactivity row={proactivity} save={save} />
                      <p className="m-0 mt-2 max-w-[var(--measure)] text-body text-fg-dimmer">Proactive items arrive as cards set to Ask. It never messages anyone for you.</p>
                    </div>
                  ) : null}
                </Section>
                <Section id="safety" title="Safety">
                  <Group label="safety">
                    <LinkRow to="/security" icon="security" title="How it keeps you safe" desc="Four steps between your question and your things, in plain words" />
                    <LinkRow to="/vault" icon="vault" title="Vault" desc="Every key and token it holds, and what each may do" />
                    <LinkRow to="/activity/permissions" icon="approvals" title="Things you've allowed" desc="Everything you allowed for good or for a task. Revoke any" />
                    <LinkRow to="/settings/privacy#levers" icon="sliders" title="When to ask me" desc="Which tools run, ask first, or are off, for every connector" />
                    <LinkRow to="/limits" icon="sliders" title="Limits" desc="How long, how far and how much it may run" />
                    <ReviewerModel lever={byKey.get("models.reviewer")} save={save} />
                    <AllowLasts />
                    <Item id="set-shortcuts" title="Single-key shortcuts"
                      desc="J and K move on Approvals; Y, T and N decide an approval card, there and wherever else it has focus. Off, a card is decided by pressing its button. Kept in this browser only.">
                      <Toggle label={singles ? "On" : "Off"} ariaLabel="Single-key shortcuts" checked={singles} onChange={setSingleKeys} testId="single-keys" />
                    </Item>
                  </Group>
                </Section>
                <Section id="notifications" title="Notifications">
                  <Group label="notifications">
                    <PushRow topic={topic} save={save} />
                  </Group>
                  <Label note="talk to it from a chat app">Chat channels</Label>
                  <Group label="chat channels">
                    <Channels />
                  </Group>
                </Section>
                <Section id="setup" title="Setup and data">
                  {settings.data ? <Setup settings={settings.data} save={save} reload={settings.reload} /> : null}
                  <div className="mt-3">
                    <Group label="account and more">
                      <LinkRow to="/settings/security" icon="user" title="Account and connected accounts" desc="Your password, the push topic and Google" />
                      <LinkRow to="/settings/data" icon="sliders" title="Data" desc="Export, backup, restore and how long Activity is kept" />
                      <LinkRow to="/settings/apps" icon="link" title="Use from other apps" desc="The address and tokens for Raycast, Open WebUI and other apps" />
                      <LinkRow to="/settings/health" icon="sliders" title="Health" desc="What is working and what is not, each with its fix" />
                    </Group>
                  </div>
                </Section>
                <p className="m-0 mt-6 text-meta text-fg-dimmer"><Version /></p>
              </div>
            )}
          </Loaded>
        </div>
        {toast}
      </div>
    </Page>
  );
}
