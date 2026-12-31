/* One listed model with the window its turns are held to, and the one number the owner may write for it. An endpoint that publishes no `context_length` (a gateway in front of a hosted model)
 * leaves the window a guess, and a guess too small compacts a long chat early, so the row says plainly which number is in force: written by you (it outranks the endpoint's), published by the endpoint, or
 * assumed. A row on this machine carries no window and is not drawn here.
 *
 * ONE SAVE LEVEL: a number typed here is only staged. The provider sheet's own Save writes it (`POST /providers/{slug}/window`, `core/api/v1/providers.py`; null takes it back), beside the key and the
 * address, and Enter in the box is that form's Save. Nothing is written from this row. */
import { useState } from "react";

import { Field } from "../../kernel/ui/Field";
import { Button } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { windowWords, type WindowFacts } from "./parts";

/** What was typed as a window: a whole number of tokens (commas, spaces and underscores allowed), or undefined when it is not one. */
export function tokensOf(text: string): number | undefined {
  const tokens = Number(text.replace(/[,\s_]/g, ""));
  return text.trim() !== "" && Number.isInteger(tokens) && tokens > 0 ? tokens : undefined;
}

export function ModelWindow({ id, facts, staged, onStage }: {
  id: string; facts: WindowFacts;
  /** What the sheet's Save will write for this model: a number, null to take the owner's back, or undefined for nothing. */
  staged: number | null | undefined; onStage: (tokens: number | null | undefined) => void;
}) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState(String(facts.owner ?? facts.tokens ?? ""));
  const words = staged === undefined ? windowWords(facts)
    : staged === null ? "your number is taken back when you press Save" : `window ${staged.toLocaleString("en-US")} · set by you when you press Save`;
  return (
    <li className="flex flex-col gap-1">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
        <span className="font-mono text-meta text-fg break-all"><Shown text={id} /></span>
        <span className="text-meta text-fg-dim">{words}</span>
        {open ? null : <Button size="xs" ghost label={`Set the window of ${id}`} onClick={() => { setText(String(facts.owner ?? facts.tokens ?? "")); setOpen(true); }}>Set window</Button>}
      </div>
      {open ? (
        <div className="flex flex-wrap items-end gap-2">
          {/* Focused as it opens, with its number selected, so a number is typed over it. It sits in the sheet's form: Enter is that form's Save. */}
          <Field label={`window of ${id}, in tokens`} labelHidden mono inputMode="numeric" value={text} className="w-52" autoFocus onFocus={(e) => e.currentTarget.select()}
            hint={text.trim() !== "" && tokensOf(text) === undefined ? "a whole number of tokens" : "how much one request to it may hold. Saved with this form's Save."}
            onChange={(e) => { setText(e.target.value); onStage(tokensOf(e.target.value)); }} />
          {facts.owner !== null ? <Button size="xs" ghost label={`Take back the window you set for ${id}`} onClick={() => { onStage(null); setOpen(false); }}>Take it back</Button> : null}
          <Button size="xs" ghost label={`Cancel the window of ${id}`} onClick={() => { onStage(undefined); setOpen(false); }}>Cancel</Button>
        </div>
      ) : null}
    </li>
  );
}
