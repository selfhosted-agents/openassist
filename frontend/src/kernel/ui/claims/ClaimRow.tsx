/* One claim: its words, what it is (a label), where it came from (a link to the chat when it names one), its day and space, how many claims
 * were built on it, and three things the owner can do to it: pin it, reword it, forget it. Moving it to an area or a person is behind Edit, one
 * tap further: the first screen carries the three the prototype draws.
 *
 * The controls fade in on hover and focus at a desk and are always drawn on a phone. They are faded, never removed, so they stay in the tab order. */
import { useRef, useState } from "react";
import { Link } from "react-router-dom";

import type { Claim } from "../../../contract/wire";
import { Icon } from "../Icon";
import { SpaceTag } from "../SpaceTag";
import { Button } from "../kit";

import { IconBtn, LabelTag, PlateRow, REACH } from "./parts";
import { CHAT, SOURCE_ICON, dayWords, labelWords, sourceLine } from "./words";

export type Acts = {
  pin: (claim: Claim) => Promise<void>;
  unpin: (pinId: string) => Promise<void>;
  /** Resolves true when the wording was saved; a refusal has been told. */
  reword: (claim: Claim, text: string) => Promise<boolean>;
  forget: (claim: Claim) => void;
  move: (claim: Claim) => void;
  /** The id the last reworded claim came back with: new words are a new claim, whose row is a new one. */
  reworded: { current: string | null };
};

/** A space's title by its name, for the chip. */
export type Spaces = Record<string, string>;

export function ClaimRow({ claim, acts, spaces, nested }: {
  claim: Claim; acts: Acts; spaces: Spaces; nested?: boolean;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(claim.text);
  const [busy, setBusy] = useState(false);
  /* FOCUS GOES BACK TO EDIT when the edit closes: its button is not drawn while the box is, so it takes focus as it is drawn again. After a Save the list is read again and the row
     that held it is gone, so the new claim's row takes it. Neither takes it from where the owner has put it while the save was on its way. */
  const closed = useRef(false);
  const form = useRef<HTMLFormElement>(null);
  const pen = (el: HTMLButtonElement | null) => {
    if (!el) return;
    const renamed = acts.reworded.current === claim.id;
    if (closed.current || (renamed && document.activeElement === document.body)) el.focus();
    closed.current = false;
    if (renamed) acts.reworded.current = null;
  };
  const close = () => { closed.current = true; setEditing(false); };
  const source = sourceLine(claim);
  const day = dayWords(claim.day);
  const named = (verb: string) => `${verb} “${claim.text}”`;
  const pinned = claim.pinned || Boolean(claim.pin);
  const changed = draft.trim() !== "" && draft.trim() !== claim.text;

  async function save() {
    setBusy(true);
    const saved = await acts.reword(claim, draft.trim());
    setBusy(false);
    if (!saved) return;
    if (document.activeElement === document.body || form.current?.contains(document.activeElement)) return close();
    acts.reworded.current = null;
    setEditing(false);
  }
  async function togglePin() {
    setBusy(true);
    try { await (claim.pinned ? acts.unpin(claim.id) : claim.pin ? acts.unpin(claim.pin) : acts.pin(claim)); }
    finally { setBusy(false); }
  }

  return (
    <>
      <PlateRow nested={nested}>
        {claim.pinned ? (
          <span title="Pinned: always handed to the model" className="mt-1 shrink-0 text-brand max-nav:hidden"><Icon name="pin" size={14} /></span>
        ) : nested ? (
          <span title="Built from the fact above" className="mt-1 shrink-0 text-fg-dimmer max-nav:hidden"><Icon name="branch" size={14} /></span>
        ) : null}
        <div className="min-w-0 flex-1 max-nav:basis-full">
          {editing ? (
            <form ref={form} className="flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); if (changed) void save(); }}>
              <input value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Edit fact" autoFocus
                onKeyDown={(e) => { if (e.key === "Escape") close(); }}
                className="h-10 min-w-48 flex-1 rounded-sm border border-line bg-surface-2 px-3 text-lead text-fg focus:border-brand" />
              <Button primary size="xs" type="submit" busy={busy} disabled={!changed}
                title={draft.trim() ? "Change the words first" : "A fact needs words"}>Save</Button>
              <Button ghost size="xs" onClick={close}>Cancel</Button>
              <Button ghost size="xs" label={named("Move")} onClick={() => { close(); acts.move(claim); }}>Move to an area or a person</Button>
            </form>
          ) : (
            <p className={`m-0 break-words ${nested ? "text-ui text-fg-dim" : "text-lead text-fg"}`}>{claim.text}</p>
          )}
          <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-meta text-fg-dimmer">
            <LabelTag label={claim.label} words={labelWords(claim)} />
            {source.chat ? (
              <Link to={`${CHAT}/${encodeURIComponent(source.chat)}`} title="Where this came from"
                className={`inline-flex items-center gap-1 text-fg-dim no-underline hover:text-brand ${REACH}`}>
                <Icon name={SOURCE_ICON[source.icon]} size={12} />{source.text}
              </Link>
            ) : (
              <span className="inline-flex items-center gap-1" title="Where this came from">
                <Icon name={SOURCE_ICON[source.icon]} size={12} />{source.text}
              </span>
            )}
            {day ? <span>· {day}</span> : null}
            {claim.space ? <SpaceTag name={claim.space} title={spaces[claim.space] ?? claim.space} /> : null}
            {claim.derived && !nested ? <span>· {claim.derived} derived</span> : null}
          </div>
        </div>
        {!editing ? (
          <div className="flex shrink-0 gap-0.5 opacity-60 hover:opacity-100 focus-within:opacity-100 max-nav:w-full max-nav:justify-end max-nav:opacity-100">
            <IconBtn icon="pin" on={pinned} label={named(pinned ? "Unpin" : "Pin")} hint={pinned ? "Unpin" : "Pin"} disabled={busy} onClick={() => void togglePin()} />
            <IconBtn ref={pen} icon="pen" label={named("Edit")} hint="Edit" onClick={() => { setDraft(claim.text); setEditing(true); }} />
            <IconBtn icon="trash" label={named("Forget")} hint="Forget" onClick={() => acts.forget(claim)} />
          </div>
        ) : null}
      </PlateRow>
      {!nested ? claim.built?.map((child) => (
        <ClaimRow key={child.id} claim={child} acts={acts} spaces={spaces} nested />
      )) : null}
    </>
  );
}
