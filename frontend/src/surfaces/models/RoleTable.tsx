/* WHO ANSWERS EACH JOB NOW (`GET /models/resolved`, `core/settings/roletable.py`): one read-only row per role — chat, reader, reviewer,
 * summariser, background, utility — with what the owner set, the model that answers it right now, why, and when it last answered. Every row
 * is the server's `resolve()`, so the table never names one model while another answers.
 * A table that did not load draws nothing: the levers below are the page, this is their reading. */
import { useState } from "react";

import { api } from "../../kernel/lib/api";
import { memberSlug } from "../../kernel/lib/words";
import { Toggle } from "../../kernel/ui/Field";
import { Button, Fold } from "../../kernel/ui/kit";
import { Said, saidOf } from "../../kernel/ui/feedback";
import { firstClause } from "./parts";

export type Resolved = {
  role: string; setting: string; answers: string[]; why: string; why_more?: string;
  /** The chat chain's backups the owner never kept: they do not answer. */
  held_back?: string[];
  last_used: { model: string; ts: number } | null;
  /** How hard the role's model thinks (`models.effort.<role>`); absent for a role with no such lever. `auto_means` null is the model's own. */
  effort?: { key: string; value: string; auto_means: string | null; refused: boolean } | null;
};

const LEVEL_WORDS: Record<string, string> = { none: "Off", low: "Low", medium: "Medium", high: "High" };
/** What a row's star says, written once under the table rather than in each cell. */
const NOT_TAKEN = "this model does not take the setting";

/** "Thinking: Auto (low)" and the levels; a write goes through `PUT /settings`, and the table reads it back. */
function Thinking({ row, save }: { row: Resolved; save?: (key: string, value: string) => Promise<unknown> }) {
  const [said, setSaid] = useState<Note>(null);
  const effort = row.effort;
  if (!effort) return <>—</>;
  const auto = effort.auto_means ? (LEVEL_WORDS[effort.auto_means] ?? effort.auto_means).toLowerCase() : "model's own";
  return (
    <div className="flex flex-col gap-1">
      <select className="input min-h-11 w-auto sm:min-h-0" aria-label={`Thinking for ${ROLE_WORDS[row.role] ?? row.role}`} value={effort.value}
        disabled={!save} data-testid={`role-${row.role}-thinking`}
        onChange={(event) => { setSaid(null); save?.(effort.key, event.target.value).catch((error: unknown) => setSaid({ text: saidOf(error), bad: true })); }}>
        <option value="auto">Auto ({auto})</option>
        {Object.entries(LEVEL_WORDS).map(([value, word]) => <option key={value} value={value}>{word}</option>)}
      </select>
      {effort.refused ? <span className="text-meta text-fg-dimmer" role="img" aria-label={NOT_TAKEN} title={NOT_TAKEN}>*</span> : null}
      <Said text={said?.text ?? null} bad={said?.bad} plain />
    </div>
  );
}

const SETTING_WORDS: Record<string, string> = { auto: "Auto", set: "Set by you", none: "Not set" };
const ROLE_WORDS: Record<string, string> = {
  chat: "Chat", reader: "Page reader", reviewer: "Safety check", summariser: "Summariser", background: "Background tasks", utility: "Utility",
  embedder: "Memory search",
};

/** "today, 14:05" or the date: when the role last answered. */
function when(ts: number): string {
  const at = new Date(ts);
  const today = new Date().toDateString() === at.toDateString();
  return today ? `today, ${at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}` : at.toLocaleDateString();
}

export function RoleTable({ rows: data, save }: { rows: readonly Resolved[]; save?: (key: string, value: string) => Promise<unknown> }) {
  if (!data.length) return null;
  return (
    <>
    <div className="overflow-x-auto rounded-card bg-surface shadow-rest" data-testid="role-table">
      <table className="w-full border-collapse text-left text-meta">
        <thead>
          <tr className="text-fg-dimmer">
            <th className="px-4 py-2 font-medium">Job</th>
            <th className="px-4 py-2 font-medium">Your setting</th>
            <th className="px-4 py-2 font-medium">Answers now</th>
            <th className="px-4 py-2 font-medium">Thinking</th>
            <th className="px-4 py-2 font-medium">Why</th>
            <th className="px-4 py-2 font-medium">Last used</th>
          </tr>
        </thead>
        <tbody>
          {data.map((row) => (
            <tr key={row.role} className="border-t border-line align-top" data-testid={`role-${row.role}`}>
              <td className="px-4 py-2 text-fg">{ROLE_WORDS[row.role] ?? row.role}</td>
              <td className="px-4 py-2 text-fg-dim">{SETTING_WORDS[row.setting] ?? row.setting}</td>
              <td className="px-4 py-2 text-fg" data-testid={`role-${row.role}-answers`}>
                {row.answers.length ? row.answers.map((name) => memberSlug(name)[1]).join(", then ") : "nobody"}
              </td>
              <td className="px-4 py-2 text-fg-dim"><Thinking row={row} save={save} /></td>
              <td className="px-4 py-2 text-fg-dim" title={[row.why, row.why_more].filter(Boolean).join(". ")}>{firstClause(row.why)}</td>
              <td className="px-4 py-2 text-fg-dimmer">
                {row.last_used ? `${memberSlug(row.last_used.model)[1] || row.last_used.model}, ${when(row.last_used.ts)}` : "—"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
    {data.some((row) => row.effort?.refused) ? <p data-testid="role-not-taken" className="m-0 text-meta text-fg-dimmer">* {NOT_TAKEN}</p> : null}
    </>
  );
}

/** `GET /models/chosen`: the note on the vault's list of chosen models. */
export type Chosen = {
  /** The model settings file a save would be refused over, by path; null when it reads. */
  routing_unreadable: string | null;
  /** Whether the vault answered: the switch and the list draw only then. */
  vault?: boolean;
  /** Whether a chat's or task's call for a model not on the list is refused. Ships off. */
  enforce?: boolean;
  /** The kept file of a list that could not be read: refusing is off until the owner turns it on again. */
  refilled_from?: string | null;
  /** The list calls may use, each with the jobs that answer from it now. */
  pairs?: { slug: string; model: string; roles: string[] }[];
  /** Models installed on this machine, not chosen, that auto would have taken: each is the owner's to take for auto. */
  offers?: { slug: string; model: string }[];
  /** Calls the vault saw for a model nobody chose, newest first. */
  refused?: { slug: string; model: string; said_role: string; outcome?: string; count: number; last_ms: number }[];
};

type Note = { text: string; bad?: boolean } | null;

/** What the vault's list of chosen models needs from the owner: a model settings file that does not read ("Reset model choices": every role
 *  goes back to the shipped choices, the file kept aside); a model installed here that auto would take if it were chosen ("Use for auto");
 *  and calls for a model nobody chose ("Choose"). Each act asks for the password (`api()`). Nothing to say draws nothing. */
export function ChosenNotes({ chosen, changed }: { chosen: Chosen | null; changed: () => void }) {
  const [said, setSaid] = useState<Note>(null);
  const [busy, setBusy] = useState("");
  /* A REFUSED ROW IS A NAME THE AGENT SENT THAT NOBODY CHOSE, perhaps an injected one: its first tap only warns, the second chooses. */
  const [warned, setWarned] = useState("");
  const act = (key: string, path: string, body: object, done: (answer: { set_aside?: string | null }) => string) => {
    setBusy(key);
    setSaid(null);
    api<{ set_aside?: string | null }>(path, { method: "POST", body })
      .then((answer) => { setSaid({ text: done(answer) }); changed(); })
      .catch((error: unknown) => setSaid({ text: saidOf(error), bad: true }))
      .finally(() => setBusy(""));
  };
  const choose = (slug: string, model: string, source: "auto" | "choose") =>
    act(`${source}:${slug}/${model}`, "/models/choose", { slug, model, source },
      () => (source === "auto" ? `${model} is chosen; auto may use it.` : `${model} on ${slug} is chosen.`));
  const offers = chosen?.offers ?? [];
  const refused = chosen?.refused ?? [];
  if (!chosen?.routing_unreadable && !offers.length && !refused.length && !chosen?.vault) return said ? <Said text={said.text} bad={said.bad} plain /> : null;
  return (
    <div className="flex flex-col gap-2 rounded-card bg-surface p-4 shadow-rest" data-testid="chosen-notes">
      {chosen?.routing_unreadable ? (
        <div className="flex flex-col gap-1.5">
          <p className="m-0 text-body text-fg">
            Your model settings file could not be read, so no model change can be saved: <span className="font-mono text-meta">{chosen.routing_unreadable}</span>
          </p>
          <div>
            <Button size="xs" onClick={() => act("reset", "/models/reset", {}, (done) => `Model choices reset to the shipped ones.${done.set_aside ? ` The old file was kept as ${done.set_aside}.` : ""}`)}
              busy={busy === "reset"} busyLabel="Resetting…" title="Every model job goes back to the shipped choices; the file is kept aside">Reset model choices</Button>
          </div>
        </div>
      ) : null}
      {offers.map(({ slug, model }) => (
        <div key={`offer-${slug}/${model}`} className="flex flex-wrap items-baseline gap-2" data-testid="chosen-offer">
          <p className="m-0 text-body text-fg">{model} is installed on this machine. Use it for auto?</p>
          <Button size="xs" onClick={() => choose(slug, model, "auto")} busy={busy === `auto:${slug}/${model}`} label={`Use ${model} for auto`}>Use for auto</Button>
        </div>
      ))}
      {refused.map(({ slug, model, said_role, count }) => (
        <div key={`refused-${slug}/${model}/${said_role}`} className="flex flex-wrap items-baseline gap-2" data-testid="chosen-refused">
          <p className="m-0 text-body text-fg">
            {count === 1 ? "A call" : `${count} calls`} asked for {model} on {slug}{said_role ? ` (${said_role})` : ""}, which you have not chosen.
          </p>
          {warned === `${slug}/${model}` ? (
            <div className="flex w-full flex-col gap-1.5" data-testid="chosen-refused-warning">
              <p className="m-0 text-body text-stop">
                The agent asked for this model; you never chose it. A page or a message the agent read can name a model, so choose it only
                if you meant to use it. It asks for your password.
              </p>
              <div className="flex gap-2">
                <Button size="xs" tone="stop" onClick={() => { setWarned(""); choose(slug, model, "choose"); }} busy={busy === `choose:${slug}/${model}`}
                  label={`Choose ${model} on ${slug} anyway`}>Choose anyway</Button>
                <Button size="xs" onClick={() => setWarned("")}>Cancel</Button>
              </div>
            </div>
          ) : (
            <Button size="xs" onClick={() => setWarned(`${slug}/${model}`)} label={`Choose ${model} on ${slug}`}>Choose</Button>
          )}
        </div>
      ))}
      {chosen?.vault ? <RefuseSwitch chosen={chosen} changed={changed} /> : null}
      {chosen?.vault ? <ChosenList pairs={chosen.pairs ?? []} changed={changed} /> : null}
      <Said text={said?.text ?? null} bad={said?.bad} plain />
    </div>
  );
}

/** "Refuse models I did not choose", off as it ships. Turning it on first lists the models it would refuse (the calls above) and
 *  waits for Turn on; the server turns it on only when every job answers from a model on the list, and says which job does not. Turning
 *  it off asks for the password (`api()`). */
function RefuseSwitch({ chosen, changed }: { chosen: Chosen; changed: () => void }) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<Note>(null);
  const on = Boolean(chosen.enforce);
  const write = (next: boolean) => {
    setBusy(true);
    setSaid(null);
    setConfirming(false);
    api("/models/enforce", { method: "POST", body: { on: next } })
      .then(() => { setSaid({ text: next ? "On. A call for a model not on your list is now refused." : "Off. Calls are counted, not refused." }); changed(); })
      .catch((error: unknown) => setSaid({ text: saidOf(error), bad: true }))
      .finally(() => setBusy(false));
  };
  const refused = [...new Map((chosen.refused ?? []).map((row) => [`${row.slug}/${row.model}`, row])).values()];
  return (
    <div className="flex flex-col gap-1.5 border-t border-line pt-2" data-testid="refuse-switch">
      <Toggle label="Refuse models I did not choose" align="start" checked={on} busy={busy} testId="refuse-toggle"
        onChange={(next) => (next ? setConfirming(true) : write(false))} />
      <p className="m-0 text-meta text-fg-dim">
        {on ? "On: a chat or task that asks for a model not on the list below is refused, and the bell says which."
          : "Off, as it ships: a call for a model not on your list is counted, not refused."}
      </p>
      {chosen.refilled_from ? (
        <p className="m-0 text-body text-stop" data-testid="refuse-set-aside">
          Your list could not be read, so it was kept as <span className="font-mono text-meta">{chosen.refilled_from}</span> and rebuilt from
          your settings. Refusing is off. Check the list, then turn it on again.
        </p>
      ) : null}
      {confirming ? (
        <div className="flex flex-col gap-1.5" data-testid="refuse-confirm">
          <p className="m-0 text-body text-fg">
            {refused.length ? `${refused.length === 1 ? "This model" : `These ${refused.length} models`} will be refused:`
              : "No call so far asked for a model off your list."}
          </p>
          {refused.length ? (
            <ul className="m-0 pl-5 text-body text-fg">{refused.map(({ slug, model }) => <li key={`${slug}/${model}`}>{model} on {slug}</li>)}</ul>
          ) : null}
          <div className="flex gap-2">
            <Button size="xs" onClick={() => write(true)}>Turn on</Button>
            <Button size="xs" onClick={() => setConfirming(false)}>Cancel</Button>
          </div>
        </div>
      ) : null}
      <Said text={said?.text ?? null} bad={said?.bad} plain />
    </div>
  );
}

/** The list calls may use, folded. A model no job answers from has Remove (it narrows, so no password); one a job uses says which. */
function ChosenList({ pairs, changed }: { pairs: NonNullable<Chosen["pairs"]>; changed: () => void }) {
  const [busy, setBusy] = useState("");
  const [said, setSaid] = useState<Note>(null);
  const remove = (slug: string, model: string) => {
    setBusy(`${slug}/${model}`);
    setSaid(null);
    api("/models/unchoose", { method: "POST", body: { slug, model } })
      .then(() => { setSaid({ text: `${model} is off the list.` }); changed(); })
      .catch((error: unknown) => setSaid({ text: saidOf(error), bad: true }))
      .finally(() => setBusy(""));
  };
  return (
    <Fold label={`Models your calls may use (${pairs.length})`} testId="chosen-list">
      <ul className="m-0 flex list-none flex-col gap-1 p-0 pt-2">
        {pairs.map(({ slug, model, roles }) => (
          <li key={`${slug}/${model}`} className="flex flex-wrap items-baseline gap-2" data-testid="chosen-pair">
            <span className="text-body text-fg">{model}</span>
            <span className="text-meta text-fg-dimmer">{slug}</span>
            {roles.length ? <span className="text-meta text-fg-dim">Used by {roles.map((role) => ROLE_WORDS[role] ?? role).join(", ")}</span> : (
              <Button size="xs" onClick={() => remove(slug, model)} busy={busy === `${slug}/${model}`} label={`Remove ${model} on ${slug}`}>Remove</Button>
            )}
          </li>
        ))}
      </ul>
      <Said text={said?.text ?? null} bad={said?.bad} plain />
    </Fold>
  );
}
