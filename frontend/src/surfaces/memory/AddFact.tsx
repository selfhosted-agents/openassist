/* Add a fact: one line the owner types, saved as their own words in today's note, where the Recent tier lists it. Reached only from a lazy
 * import so the dialog library stays out of first paint. A refusal (a line shaped like a secret, one too long) is told in the sheet and the
 * words stay for another try. */
import { useState } from "react";

import { Field } from "../../kernel/ui/Field";
import { Button } from "../../kernel/ui/kit";
import { Sheet, SheetClose } from "../../kernel/ui/Sheet";

export default function AddFact({ onAdd, onClose }: {
  /** Resolves null when the fact was written, else the sentence it was refused with. */
  onAdd: (text: string) => Promise<string | null>; onClose: () => void;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<string | null>(null);

  async function add() {
    setBusy(true); setRefused(null);
    const said = await onAdd(text.trim());
    setBusy(false);
    if (said) setRefused(said); else onClose();
  }
  return (
    <Sheet title="Add a fact" description="Saved as your own words in today's note." onClose={onClose} width="w-[min(30rem,92vw)]">
      <form className="flex flex-col gap-4 p-4" onSubmit={(e) => { e.preventDefault(); if (text.trim()) void add(); }}>
        <Field label="Fact" value={text} autoFocus onChange={(e) => setText(e.target.value)}
          placeholder="e.g. My favourite colour is green" error={refused} />
        <div className="flex flex-wrap justify-end gap-2">
          <SheetClose asChild><Button ghost size="xs" onClick={onClose}>Cancel</Button></SheetClose>
          <Button primary type="submit" busy={busy} disabled={!text.trim()} title="Write the fact first">Add</Button>
        </div>
      </form>
    </Sheet>
  );
}
