/* Settings › You: the sign-out row and the time zone.
 *
 * SIGN OUT is `POST /logout` (`kernel/lib/signout.ts`): this browser only; a password change is what ends the others. It is drawn here and on
 * the account page (`/settings/security`).
 * TIME ZONE is the `assistant.tz` lever (`core/settings/tz.py`): an IANA name from the lever's own `choices` (what this machine's zoneinfo
 * knows), typed into a searchable box or taken from this browser in one tap. Unset, the lever's value is the zone in force (the server's
 * default), so the row always names a zone. The server validates; its sentence is shown as it says it. */
import { useId, useState } from "react";

import { signOut } from "../../kernel/lib/signout";
import { Button } from "../../kernel/ui/kit";
import { Said, errorText, notSaved } from "../../kernel/ui/feedback";

import { Item, type Save, type Setting } from "./parts";

export const TZ_KEY = "assistant.tz";

/** This browser's zone, or "" when it cannot say. */
export const browserZone = (): string => {
  try { return Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch { return ""; }
};

export function SignOutItem({ go }: { go?: (to: string) => void }) {
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const leave = () => {
    setBusy(true);
    setSaid(null);
    signOut(go).catch((e: unknown) => { setSaid(`Not signed out: ${errorText(e)}`); setBusy(false); });
  };
  return (
    <Item id="set-signout" title="Sign out" desc="Signs this browser out and clears what it kept. Your other devices stay signed in."
      below={<Said text={said} bad plain />}>
      <Button onClick={leave} busy={busy} busyLabel="Signing out…">Sign out</Button>
    </Item>
  );
}

export function TimezoneItem({ row, save }: { row: Setting; save: Save }) {
  const list = useId();
  const saved = String(row.value ?? "");
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null);
  const typed = draft ?? saved;
  const known = row.choices.includes(typed.trim());
  const here = browserZone();
  const put = (zone: string) => {
    setBusy(true);
    setSaid(null);
    save(row.key, zone)
      .then(() => { setDraft(null); setSaid({ text: `Saved. Times now follow ${zone}.` }); })
      .catch((e: unknown) => setSaid({ text: notSaved(e), bad: true }))
      .finally(() => setBusy(false));
  };
  return (
    <Item id="set-timezone" data-spec="assistant.tz" title="Time zone" desc="Memory's days, quiet hours and tasks on your zone follow this. The daily spend limit still resets at midnight UTC."
      below={<>
        {here && here !== saved && row.choices.includes(here)
          ? <p className="m-0 mt-1"><Button size="xs" disabled={busy} onClick={() => put(here)} title="Sets the zone to the one this browser is in">{`Use this browser's zone (${here})`}</Button></p> : null}
        {draft !== null && typed.trim() && !known
          ? <p id={`${list}-why`} className="m-0 mt-1 text-meta text-fg-dim">{`"${typed.trim()}" is not a zone this machine knows. Pick one from the list, such as Europe/London.`}</p> : null}
        <Said text={said?.text ?? null} bad={said?.bad} plain />
      </>}>
      <form className="flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); if (known && typed.trim() !== saved) put(typed.trim()); }}>
        <label className="sr-only" htmlFor={`${list}-in`}>Time zone</label>
        <input id={`${list}-in`} list={list} className="input min-h-11 w-56 sm:min-h-0" value={typed} autoComplete="off" spellCheck={false}
          aria-invalid={!known || undefined} aria-describedby={!known ? `${list}-why` : undefined} onChange={(e) => { setDraft(e.target.value); setSaid(null); }} />
        <datalist id={list}>{row.choices.map((zone) => <option key={zone} value={zone} />)}</datalist>
        {draft !== null && draft.trim() !== saved
          ? <Button type="submit" busy={busy} disabled={!known}>Save</Button> : null}
      </form>
    </Item>
  );
}
