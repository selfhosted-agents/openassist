/* The install card and the tap on it. The card is the `PLUGIN:install` approval's `preview.plugin`; Install approves it, and only
 * then is the folder saved (`PUT /plugins/{name}/settings` needs the plugin to exist), and the Google connect follows from what the
 * tap answered. Cancel records a no and writes nothing. A card already decided is drawn as a record of what it asked. A
 * `PLUGIN:update` card is the same card for the new pin, with what grew over the accepted one at its top: Update approves it, and the
 * folders the owner already gave are kept, so it asks for none. A token the plugin names and the vault does not hold is pasted on the card, as the prototype has it, and Install waits for it unless the list marks it optional;
 * it is held in this page's memory, never sent with the tap, and handed to the vault (`POST /plugins/{name}/secrets`, which needs the plugin to exist) only once the install is taken. */
import { useEffect, useState, type KeyboardEvent } from "react";

import type { Approval, DecideResult } from "../../kernel/lib/approvaltypes";
import type { CardTool, PluginCard } from "../../contract/wire";
import { api, ApiError, endAction, oneAction, type OneAction } from "../../kernel/lib/api";
import { AllowWarning } from "../../kernel/ui/AllowWarning";
import { Expires } from "../../kernel/ui/Expires";
import { EXPIRED_WORDS, useExpiry } from "../../kernel/lib/expiry";
import { Button, Card, Kbd } from "../../kernel/ui/kit";
import { PluginAvatar } from "../../kernel/ui/PluginAvatar";
import { Shown } from "../../kernel/ui/Shown";
import { Empty } from "../../kernel/ui/State";
import { clock } from "../../kernel/ui/clock";
import { errorText, Said } from "../../kernel/ui/feedback";
import { UNBOUND } from "../../kernel/shell/cardWords";
import { pageOf, useAgain } from "./again";
import { CardView, useSections, type Switches, type Tokens } from "./CardView";
import { ConnectStep } from "./ConnectStep";
import { emptyPicks, FolderInput, named, SavedFolders, type Picks, type Saved } from "./FolderInput";
import { allowReason, alsoCancelled, needsWarning, NOT_INSTALLED, PASTE_TOKEN, PICK_A_FOLDER, PICK_NEXT, SAVING, tokenKept, tokenNotKept, unsaved, openEvery, titleOf, UNREADABLE, WITHDRAWN, wordsOf, cap } from "./words";
import type { InstallJob as Job, Posture } from "./types";

type Out =
  | { kind: "installed"; connect: NonNullable<DecideResult["connect"]>; output: string }
  | { kind: "stopped"; text: string }
  | { kind: "denied"; alongside: string[] };

/** What the owner chose for a tool on the card, and whether they confirmed its warning. */
type Chosen = Record<string, { to: Posture; confirmed: boolean }>;

/** The tap binds what the card showed: its fingerprint goes back with the decision, and the console refuses one whose action moved. An install's tap also
 *  carries the position the owner chose for each tool they changed, which the console writes with the install and holds to the same warning as a plugin's page. */
const decide = (row: Approval, decision: "approve" | "deny", chosen: Chosen = {}, one?: OneAction) => {
  const postures = Object.fromEntries(Object.entries(chosen).map(([tool, c]) => [tool, { posture: c.to, ...(c.confirmed ? { confirm: true } : {}) }]));
  return api<DecideResult>(`/approvals/${row.id}/decide`, { method: "POST", action: one,
    body: { decision, content_sha256: row.content_sha256 ?? undefined, ...(decision === "approve" && Object.keys(postures).length ? { postures } : {}) } });
};

/** The jobs a page is told to cancel with its card (`?with=`): 32 hex characters each, so nothing else is ever sent to the install route. */
export const withJobs = (raw: string | null): string[] => (raw ?? "").split(",").filter((j) => /^[0-9a-f]{32}$/.test(j));

/** How long a card that has not been filed yet is waited for, and how often it is looked for. */
const ALONGSIDE_POLL_MS = 1000;
const ALONGSIDE_TRIES = 30;

/** CANCELLING A SPACE'S CARD CANCELS THE CARDS THE SAME CREATE STARTED BESIDE IT: New space starts the card of each plugin it pre-picks when the owner taps Create,
 *  and the address of the space's card names those jobs. A card that has been decided since is left as it is; one that cannot be cancelled is left waiting, and is the owner's. A job
 *  that has not filed its card yet (it is still resolving the plugin) is waited for, a little, and then cancelled the moment its card exists: the plugin card must not turn up after
 *  the space it belonged to was declined. The address is the owner's to edit, so it only NAMES jobs: a card is cancelled only when its plugin is one the space's own card suggests (`suggested`, the
 *  space's `plugins` in the fingerprinted card), so a crafted link cannot make Cancel on a space cancel an install it never started. Returns the titles of the cards that were cancelled. */
async function cancelAlongside(jobs: string[], suggested: string[]): Promise<string[]> {
  const gone: string[] = [];
  for (const job of jobs) {
    try {
      let made = await api<Job>(`/plugins/install/${job}`);
      for (let n = 0; made.card_id === undefined && made.state === "installing" && n < ALONGSIDE_TRIES; n++) {
        await new Promise((resolve) => setTimeout(resolve, ALONGSIDE_POLL_MS));
        made = await api<Job>(`/plugins/install/${job}`);
      }
      if (made.card_id === undefined) continue;
      const other = await api<Approval>(`/approvals/${made.card_id}`);
      if (other.decided_at != null || other.rule !== "PLUGIN:install") continue;
      const shown = readable(other.preview?.plugin);
      if (!shown || !suggested.includes(shown.source)) continue;
      await decide(other, "deny");
      gone.push(titleOf(shown.name));
    } catch { /* it stays waiting, and is still the owner's to cancel */ }
  }
  return gone;
}

/** The card as the console filed it, or null when it is not one this page can draw whole. A decided row no longer carries a preview:
 *  the card is in its digest, beside the job. */
function readable(card: unknown): PluginCard | null {
  const c = card as Partial<PluginCard> | null | undefined;
  const lists = ["hosts", "services", "secrets", "files", "tools", "skills", "can", "cant", "inferred"] as const;
  return c && typeof c.name === "string" && typeof c.image?.ref === "string" && lists.every((k) => Array.isArray(c[k])) ? (c as PluginCard) : null;
}
function recorded(row: Approval): PluginCard | null {
  try { return readable(JSON.parse(row.input_digest ?? "").plugin); } catch { return null; }
}

/** The card's one line when the plugin's tools alone would fill the default local model's window: what happens, and what the owner is offered then. */
const fitWords = (card: PluginCard, model: string): string =>
  `${titleOf(card.name)}\u2019s tools alone fill ${model}\u2019s window here, so a chat on it will offer to send without them.`;

/** Where an installed plugin goes next: its page, and a chat to try it in. A space opens as a space. With a step still to do (`then`), that step is the
 *  primary button and these two step back. */
const OpenIt = ({ card, then = false }: { card: PluginCard; then?: boolean }) => (
  <div className="flex flex-wrap justify-center gap-3">
    {card.space ? <Button primary={!then} to={`/spaces/${encodeURIComponent(card.name)}`}>Open space</Button>
      : <Button primary={!then} to={`/plugins/${encodeURIComponent(card.name)}`}>Open connector</Button>}
    <Button to="/chat">Try it in chat</Button>
  </div>
);

/** A plugin whose folders are added one by one (`many`) took none on its card, so it can reach nothing yet: the one step it needs is next, and its page opens on the picker. */
export const slotOf = (card: PluginCard) => (card.update || card.space ? undefined : card.files.find((f) => f.many));
function PickFolderNext({ card }: { card: PluginCard }) {
  return (
    <div data-testid="next-pick-folder" className="flex flex-col items-center gap-2">
      <p className="m-0 max-w-[62ch] text-body text-fg">{`${titleOf(card.name)} can't see any folder yet. Pick the first one it may use.`}</p>
      <Button primary to={`/plugins/${encodeURIComponent(card.name)}?pick=folder`}>Pick a folder</Button>
    </div>
  );
}

/** A card the owner already answered: what it asked, and what the answer was. */
function Decided({ row, card, job }: { row: Approval; card: PluginCard; job?: Job | null }) {
  const sections = useSections(card);
  const words = wordsOf(card);
  const at = row.decided_at ? clock(row.decided_at) : "";
  const approved = row.decision === "approved" && !job?.error;
  const [state, line] = row.decision === "expired" ? ["withdrawn", row.decided_reason || WITHDRAWN]
    : row.decision !== "approved" ? [words.no, `${cap(words.no)} · turned down · ${at}`]
    : job?.error ? [words.no, words.failed(job.error)]
    : job?.state === "installed" ? [words.yes, `${cap(words.yes)} · ${at}`] : ["approved", `Approved · ${at}`];
  return (
    <Card>
      <CardView card={card} eyebrow={`${words.verb} · ${state}`} sections={sections}>
        <p role="status" className="m-0 text-ui text-fg break-words">{line}</p>
        {approved ? <OpenIt card={card} /> : null}
      </CardView>
    </Card>
  );
}

function Waiting({ row, card, job, reload, alongside }: { row: Approval; card: PluginCard; job?: Job | null; reload: () => void; alongside: string[] }) {
  const again = useAgain();
  const sections = useSections(card);
  const words = wordsOf(card);
  /* An update keeps the folders the owner already gave, so it asks for none; a folder slot (`many`) takes none until the owner adds one, from a space's Sources. */
  const asked = { ...card, files: card.update ? [] : card.files.filter((f) => !f.many) };
  const [picks, setPicks] = useState<Picks>(() => emptyPicks(asked));
  const [out, setOut] = useState<Out | null>(null);
  /* AT ITS DEADLINE THE CARD CLOSES HERE TOO, as every approval card does: Install, Cancel and Y/N go with it (they wait on `out`), not only its words. */
  const expiry = useExpiry(row.expires_at);
  useEffect(() => { if (expiry.expired) setOut((now) => now ?? { kind: "stopped", text: EXPIRED_WORDS }); }, [expiry.expired]);
  const [saved, setSaved] = useState<{ rows?: Saved[]; error?: string } | null>(null);
  /* The owner's say over the tools, for an install: an update keeps the positions already given and a space has none. */
  const [chosen, setChosen] = useState<Chosen>({});
  const [warn, setWarn] = useState<CardTool | null>(null);
  const at = (tool: CardTool) => chosen[tool.name]?.to ?? (tool.default_posture as Posture);
  const switches: Switches | undefined = card.update || card.space || out ? undefined : {
    at,
    set: (tool, to) => {
      if (to === at(tool)) return;
      if (to === "allow" && to !== tool.default_posture && needsWarning(tool)) return setWarn(tool);
      setChosen(({ [tool.name]: _, ...rest }) => (to === tool.default_posture ? rest : { ...rest, [tool.name]: { to, confirmed: false } }));
    },
  };
  const confirmAllow = () => {
    if (warn) setChosen((c) => ({ ...c, [warn.name]: { to: "allow", confirmed: true } }));
    setWarn(null);
  };
  const [busy, setBusy] = useState<"install" | "deny" | "save" | null>(null);
  const [said, setSaid] = useState<{ text: string; again?: boolean } | null>(null);
  /* The tokens to paste: an install's, for each `token` secret the vault does not hold; Install waits only for those not `optional`. An update and a space have none. */
  const unheld = card.update || card.space ? [] : card.secrets.filter((x) => x.kind === "token" && !x.held);
  const asking = unheld.map((x) => x.name);
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [kept, setKept] = useState<{ names: string[]; failed: { name: string; why: string }[] } | null>(null);
  const tokens: Tokens | undefined = asking.length && !out ? { value: (n) => typed[n] ?? "", set: (n, v) => setTyped((t) => ({ ...t, [n]: v })) } : undefined;
  const reason = row.preview_verified === false ? UNBOUND : !named(picks) ? PICK_A_FOLDER : sections.left.length ? openEvery(sections.left)
    : unheld.some((x) => !x.optional && !(typed[x.name] ?? "").trim()) ? PASTE_TOKEN : null;
  /* Each token goes to the vault on its own once the install is taken, and the page then forgets it; one that is refused is named and the plugin stays installed. */
  const handOver = async (one?: OneAction) => {
    const done = { names: [] as string[], failed: [] as { name: string; why: string }[] };
    for (const name of asking.filter((n) => (typed[n] ?? "").trim())) {
      try { await api(`/plugins/${encodeURIComponent(card.name)}/secrets`, { method: "POST", action: one, body: { name, value: typed[name] } }); done.names.push(name); }
      catch (e) { done.failed.push({ name, why: errorText(e) }); }
    }
    setTyped({});
    setKept(done);
  };

  const save = (one?: OneAction) => {
    setBusy("save");
    const files = asked.files.map((f) => ({ path: f.path, host_dir: (picks[f.path]?.dir ?? "").trim(), mode: picks[f.path]?.mode ?? "ro" }));
    return api<{ files: Saved[] }>(`/plugins/${encodeURIComponent(card.name)}/settings`, { method: "PUT", action: one, body: { files } })
      .then((r) => setSaved({ rows: r.files }))
      .catch((e: unknown) => setSaved({ error: errorText(e) }))
      .finally(() => setBusy(null));
  };
  const refused = (e: unknown) => {
    if (e instanceof ApiError && e.status === 409 && e.code === "expired") setOut({ kind: "stopped", text: e.message });
    else setSaid({ text: errorText(e), again: e instanceof ApiError && e.code === "changed" });
  };
  const install = () => {
    if (busy) return;
    setBusy("install");
    setSaid(null);
    /* ONE PRESS, ONE PASSWORD: the install, its tokens and its folders are one act, so the password typed for the first goes with the rest. */
    const one = oneAction();
    decide(row, "approve", chosen, one)
      .then((r) => {
        if (r.status === "failed" || r.status === "withdrawn" || r.status === "running") {
          setOut({ kind: "stopped", text: (r.status === "failed" ? r.output : r.note) ?? `The card was ${words.no}.` });
          return undefined;
        }
        setOut({ kind: "installed", connect: r.connect ?? [], output: r.output ?? "" });
        return Promise.all([asking.length ? handOver(one) : undefined, asked.files.length ? save(one) : undefined]);
      })
      .catch(refused)
      .finally(() => { endAction(one); setBusy(null); });
  };
  const deny = () => {
    if (busy) return;
    setBusy("deny");
    setSaid(null);
    decide(row, "deny")
      .then(() => {
        setOut({ kind: "denied", alongside: [] });
        /* The space's card is answered at once; the cards that came with it are cancelled behind it, and the line that says so appears when they are. */
        if (card.space && alongside.length) void cancelAlongside(alongside, card.space.plugins).then((gone) => setOut((now) => (now?.kind === "denied" && gone.length ? { kind: "denied", alongside: gone } : now)));
      })
      .catch(refused).finally(() => setBusy(null));
  };
  /* Y and N while the card has focus, as on every approval card; not from a field, not with a modifier. */
  const onKey = (e: KeyboardEvent<HTMLElement>) => {
    if (e.metaKey || e.ctrlKey || e.altKey || e.repeat || busy || out || /^(INPUT|TEXTAREA|SELECT)$/.test((e.target as HTMLElement).tagName)) return;
    const key = e.key.toLowerCase();
    if (key === "y" && !reason) { e.preventDefault(); install(); }
    if (key === "n") { e.preventDefault(); deny(); }
  };

  /* The sign-in follows the folder: a plugin that declares one is offered it only once the save went through. */
  const ready = !asked.files.length || !!saved?.rows;
  const picker = saved?.rows ? <SavedFolders rows={saved.rows} /> : (<>
    <FolderInput files={asked.files} picks={picks} plugin={card.name} readOnly={card.tier === "high"} onPick={(path, pick) => setPicks((p) => ({ ...p, [path]: pick }))} />
    {out ? <div className="mt-2"><Button busy={busy === "save"} disabled={!named(picks)} title={PICK_A_FOLDER} onClick={() => { void save(); }}>Save folder</Button></div> : null}
  </>);
  /* On the card the picker is the Folders row; after the tap it is a block of the installed page, which is where the save and its answer are told. */
  const files = (
    <div className="w-full max-w-[38rem] border-t border-line pt-3 text-left">
      <h3 className="m-0 mb-2 font-mono text-eyebrow uppercase text-fg-dimmer">Files</h3>
      {picker}
    </div>
  );
  const folders = out ? undefined : asked.files.length ? { summary: named(picks) ? `${asked.files.length} folder${asked.files.length === 1 ? "" : "s"}` : "pick one", body: picker }
    : slotOf(card) ? { summary: PICK_NEXT.summary, body: <p className="m-0 text-body text-fg-dim">{PICK_NEXT.body}</p> } : undefined;
  /* The page that follows the tap: what was installed, how it starts, and where to go next, with the folder's save and the sign-in the tap left to do. */
  if (out?.kind === "installed") {
    const title = card.space ? card.space.title : titleOf(card.name);
    return (
      <Card>
        <div role="status" className="flex flex-col items-center gap-3 px-2 py-6 text-center">
          <PluginAvatar name={title} large />
          <h2 className="m-0 text-title font-bold text-fg"><Shown text={`${title} is ${words.yes}`} /></h2>
          {saved?.error && !ready
            ? <p role="alert" className="m-0 max-w-[62ch] text-ui text-stop break-words">{unsaved(saved.error)}</p>
            : <p className="m-0 max-w-[62ch] text-body text-fg-dim">{ready ? words.done : SAVING}</p>}
          {out.output ? <p className="m-0 max-w-[62ch] text-meta text-fg-dim break-words">{out.output}</p> : null}
          {kept?.names.length ? <p className="m-0 max-w-[62ch] text-meta text-fg-dim">{tokenKept(kept.names)}</p> : null}
          {kept?.failed.map((f) => <p key={f.name} role="alert" className="m-0 max-w-[62ch] text-ui text-stop break-words">{tokenNotKept(f.name, f.why)}</p>)}
          {asked.files.length ? files : null}
          {ready ? <ConnectStep card={card} flows={out.connect} /> : null}
          {slotOf(card) ? <PickFolderNext card={card} /> : null}
          <OpenIt card={card} then={Boolean(slotOf(card)) || (ready && out.connect.some((flow) => flow.url || flow.levels?.length))} />
        </div>
      </Card>
    );
  }
  return (
    <Card tone={out ? undefined : "signal"} strip={!out}>
      <div role="region" aria-label="install card" tabIndex={-1} onKeyDown={onKey} className="outline-none">
        <CardView card={card} signal={!out} sections={sections} switches={switches} tokens={tokens} folders={folders}
          eyebrow={!out ? words.waiting : `${words.verb} · ${words.no}`}>
          {/* ONE LINE, before the tap: the tools alone would fill the default local model's window, so its first chat is refused until the owner picks a way out. */}
          {!out && job?.fit ? <p role="note" data-testid="fit-note" className="m-0 text-meta text-fg-dim break-words">{fitWords(card, job.fit.model)}</p> : null}
          {/* WHEN IT CLOSES UNANSWERED, as on every approval card (`Expires`): the console closes it then, and a tap after it is refused. */}
          {!out && row.expires_at ? <p className="m-0 text-meta text-fg-dimmer"><Expires at={row.expires_at} className="tnum" /></p> : null}
          {!out ? (
            <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line pt-3">
              <span className={`mr-auto min-w-0 text-meta ${reason ? "text-fg-dim" : "text-fg-dimmer"}`}>
                {reason ?? <span data-keys="" className="max-nav:hidden pointer-coarse:hidden"><Kbd>Y</Kbd> {words.keys} · <Kbd>N</Kbd> cancel</span>}
              </span>
              <Button ghost busy={busy === "deny"} onClick={deny}>Cancel</Button>
              <Button primary busy={busy === "install"} busyLabel={words.doing} disabled={!!reason} title={reason ?? undefined} onClick={install}>{words.verb}</Button>
            </div>
          ) : (
            <div role="status" className="flex flex-col gap-2 border-t border-line pt-3">
              <p className="m-0 text-ui text-fg break-words">{out.kind === "denied" ? words.undone : out.text}</p>
              {out.kind === "denied" && out.alongside.length ? <p data-testid="cancelled-alongside" className="m-0 text-body text-fg-dim break-words">{alsoCancelled(out.alongside)}</p> : null}
              <div><Button to={out.kind === "denied" ? (card.space ? "/spaces" : "/plugins") : card.update ? pageOf(card.name) : again}>{out.kind === "denied" ? (card.space ? "Back to Spaces" : "Back to Connectors") : "Try again"}</Button></div>
            </div>
          )}
          <Said bad text={said?.text ?? null} />
          {said?.again ? <div><Button size="xs" onClick={reload}>Read the card again</Button></div> : null}
        </CardView>
      </div>
      {warn ? <AllowWarning sheet tool={warn.name} posture={at(warn)} reason={allowReason(card, warn)} onConfirm={confirmAllow} onKeep={() => setWarn(null)} /> : null}
    </Card>
  );
}

export function InstallCard({ row, job, reload, alongside = [] }: { row: Approval; job?: Job | null; reload: () => void; alongside?: string[] }) {
  const [stopped, setStopped] = useState(false);
  if (row.rule !== "PLUGIN:install" && row.rule !== "PLUGIN:update") return <Empty title="That is not an install card." hint="Only a connector's install or update card is drawn here." />;
  const decided = row.decided_at != null;
  const card = decided ? recorded(row) : readable(row.preview?.plugin);
  if (card) return decided ? <Decided row={row} card={card} job={job} /> : <Waiting key={row.content_sha256 ?? row.id} row={row} card={card} job={job} reload={reload} alongside={alongside} />;
  return (
    <Card tone="signal">
      <p role="alert" className="m-0 text-body text-fg">{decided ? "This card was decided, and the record of it could not be read." : UNREADABLE}</p>
      {decided || stopped ? null : (
        <div className="mt-3"><Button onClick={() => { void decide(row, "deny").then(() => setStopped(true)); }}>Cancel</Button></div>
      )}
      {stopped ? <p role="status" className="m-0 mt-3 text-ui text-fg">{NOT_INSTALLED}</p> : null}
    </Card>
  );
}
