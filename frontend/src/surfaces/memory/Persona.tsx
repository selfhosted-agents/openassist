/* Memory › Persona: four fields that say how the assistant talks. The name and what it calls you are settings; the tone and the standing instructions compile to PERSONA.md, which is
 * re-read on every turn, so a change is in the next answer. BESIDE THE FIELDS is a preview of how the next chat opens: ONE SAMPLE GREETING built from the name, what it calls you and the
 * tone as they stand in the form (the real opening is several hundred words of rules, and drawing them was the raw system prompt with its line breaks written out).
 * The greeting follows the keys at once. What the persona's own text adds to every turn in tokens comes from `POST /memory/persona/preview`, a moment after the last key; nothing is
 * saved. The saved text longer than a turn is given is said (`cut`).
 *
 * Standing instructions are style and habits. Permissions live in the switches and the sentinel, never in this text: what is written here asks
 * the model, and the sentinel decides whatever it says. */
import { useEffect, useRef, useState } from "react";

import type { PersonaPreview, PersonaRead } from "../../contract/wire";
import { api, ApiError } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { Field } from "../../kernel/ui/Field";
import { Button } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { Loaded } from "../../kernel/ui/State";

import { useMemory } from "./context";

type Fields = { name: string; you: string; tone: string; rules: string };
const BLANK: Fields = { name: "Assistant", you: "", tone: "", rules: "" };
const fieldsOf = (d: PersonaRead): Fields => ({ name: d.name, you: d.you, tone: d.tone, rules: d.rules });
/** How long the fields rest before the preview is asked for. */
const PREVIEW_AFTER_MS = 300;
const same = (a: Fields, b: Fields) => a.name === b.name && a.you === b.you && a.tone === b.tone && a.rules === b.rules;

/** What the count is of: the tone and the standing instructions, which are the whole of `PERSONA.md`. The name and what it calls you ride on every turn too, a few tokens
 *  more that the count leaves out, so the line names the fields it counts and never says "your persona" adds none. */
function fieldsAdd(tokens: number): string {
  return tokens > 0 ? `Your tone and instructions add about ${tokens} tokens to every turn` : "Your tone and instructions are empty, so they add nothing to a turn";
}

/** One sample of how a chat opens, from the name and the form of address as typed. A blank form of address says nothing: it never becomes "the owner". */
export function sampleGreeting({ name, you }: Pick<Fields, "name" | "you">): string {
  const who = name.trim() || BLANK.name;
  return `${you.trim() ? `Hi ${you.trim()}.` : "Hi."} I'm ${who}. What can I help with?`;
}

export default function PersonaTab() {
  const { version } = useMemory();
  const persona = useResource<PersonaRead>(() => api<PersonaRead>("/memory/persona"), [version]);
  return (
    <Loaded resource={persona} skeleton={5} read="the persona">
      {(doc) => <Editor key={doc.sha256 ?? "new"} doc={doc} reload={persona.reload} />}
    </Loaded>
  );
}

function Editor({ doc, reload }: { doc: PersonaRead; reload: () => void }) {
  const { say } = useMemory();
  const saved = fieldsOf(doc);
  const [draft, setDraft] = useState<Fields>(saved);
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<string | null>(null);
  const dirty = !same(draft, saved);
  /* THE TOKEN COUNT OF THE FIELDS AS THEY STAND: asked a moment after the last key, never while they are as saved (the page read the saved count already), and an answer to an older
     draft is dropped. A count that cannot be read leaves the saved one on show, and says so. */
  const [preview, setPreview] = useState<PersonaPreview | null>(null);
  const [unread, setUnread] = useState(false);
  const asked = useRef(0);
  useEffect(() => {
    const turn = ++asked.current;
    setPreview(null);
    setUnread(false);
    if (!dirty) return;
    const timer = setTimeout(() => {
      api<PersonaPreview>("/memory/persona/preview", { method: "POST", body: draft })
        .then((got) => { if (turn === asked.current) setPreview(got); })
        .catch(() => { if (turn === asked.current) setUnread(true); });
    }, PREVIEW_AFTER_MS);
    return () => clearTimeout(timer);
  }, [draft, dirty]);
  const shown = preview ?? doc;
  const set = (key: keyof Fields) => (e: { target: { value: string } }) => setDraft((d) => ({ ...d, [key]: e.target.value }));

  async function put(fields: Fields, sha: string | null): Promise<PersonaRead> {
    return api<PersonaRead>("/memory/persona", { method: "PUT", body: { ...fields, expect_sha256: sha ?? "NEW_FILE" } });
  }
  async function save(fields: Fields, said: string) {
    setBusy(true); setRefused(null);
    try {
      const got = await put(fields, doc.sha256);
      say({ text: said, undo: async () => { await put(saved, got.sha256); reload(); } });
      reload();
    } catch (e) {
      setRefused(e instanceof ApiError && e.status === 409
        ? "PERSONA.md changed since you opened it, so nothing was written. Reload and edit again."
        : e instanceof Error ? e.message : String(e));
    } finally { setBusy(false); }
  }

  const over = doc.bytes_used - doc.bytes_budget;
  return (
    <div className="flex flex-col gap-5">
      <div className="grid items-start gap-5 nav:grid-cols-[minmax(0,1fr)_minmax(0,20rem)]">
      <form className="flex flex-col gap-4 rounded-l bg-surface p-5 shadow-rest"
        onSubmit={(e) => { e.preventDefault(); if (dirty && draft.name.trim()) void save(draft, "Persona saved."); }}>
        <Field label="Assistant name" value={draft.name} onChange={set("name")} maxLength={60} required className="max-nav:[&_input]:min-h-11" />
        <Field label="What it calls you" value={draft.you} onChange={set("you")} maxLength={60}
          hint="Left blank, it just says “you”." className="max-nav:[&_input]:min-h-11" />
        <Field as="textarea" label="Tone" rows={3} value={draft.tone} onChange={set("tone")} />
        <Field as="textarea" label="Standing instructions" rows={6} mono value={draft.rules} onChange={set("rules")}
          hint="Style and habits only. Permissions live in the switches, never here." />
        {refused ? <p role="alert" className="m-0 text-ui text-stop">{refused}</p> : null}
        <div className="flex flex-wrap gap-2.5">
          <Button primary type="submit" busy={busy} disabled={!dirty || !draft.name.trim()}
            title={!draft.name.trim() ? "The assistant needs a name" : "Change something first"}>Save persona</Button>
          <Button ghost size="xs" busy={busy} disabled={same(saved, BLANK) && !dirty}
            title="Already as a fresh install has it" onClick={() => void save(BLANK, "Persona reset.")}>Reset</Button>
        </div>
      </form>
      <aside aria-label="preview" className="rounded-l bg-surface p-5 shadow-rest">
        <h3 className="m-0 text-lead font-semibold text-fg">Preview</h3>
        <p className="m-0 mt-1 text-meta text-fg-dimmer">{dirty ? "A sample of how the next chat opens, with your changes." : "A sample of how the next chat opens."}</p>
        <div data-testid="persona-preview" className="mt-3 whitespace-pre-wrap text-body text-fg-dim [overflow-wrap:anywhere]"><Shown text={sampleGreeting(draft)} /></div>
        {draft.tone.trim() ? (
          <p data-testid="persona-tone" className="m-0 mt-2 line-clamp-3 whitespace-pre-wrap text-meta text-fg-dimmer [overflow-wrap:anywhere]">Tone: {draft.tone.trim()}</p>
        ) : null}
        <p className="m-0 mt-3 text-meta text-fg-dimmer">{
          unread ? `Your changes could not be counted, so this is the saved count. ${fieldsAdd(doc.tokens)}.`
            : `${fieldsAdd(shown.tokens)}.`}</p>
      </aside>
      </div>
      {doc.cut ? (
        <p role="alert" className="m-0 text-meta text-stop">
          That is {over} bytes past the cap. A turn is given the first {doc.bytes_budget} bytes, cut at a line break.
        </p>
      ) : null}
    </div>
  );
}
