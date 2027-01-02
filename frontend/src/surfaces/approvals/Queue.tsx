/* What is waiting: every card the queue holds from any source, newest first, as a list beside the one card in front of you. The card is
 * the thread's own approval card, so a tap, a key and an `always` confirm behave as they do there; this page adds the list, the way on to
 * the turn it belongs to, and J and K (while the single-key switch is on). A card with no conversation is listed like any other and says so.
 * Deciding a card moves to the next at once (the decide itself is held for Undo) and reads the queue again once the answer is in. */
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import type { Approval } from "../../kernel/lib/approvaltypes";
import { useHeld, type Outcome } from "../../kernel/lib/decidehold";
import { askTitle, unclearLine } from "../../kernel/lib/askTitle";
import { backgroundOf, inChat } from "../../kernel/lib/background";
import { pluginName, shortTool, type Named } from "../../kernel/lib/pluginName";
import { useSingleKeys } from "../../kernel/lib/singlekeys";
import type { Resource } from "../../kernel/lib/useResource";
import { ApprovalCard } from "../../kernel/shell/ApprovalCard";
import { isInstallCard } from "../../kernel/shell/cardWords";
import { parkedTitle } from "../../kernel/shell/ParkedNote";
import { mailOf } from "../../kernel/shell/mailfields";
import { Icon } from "../../kernel/ui/Icon";
import { Expires } from "../../kernel/ui/Expires";
import { Kbd } from "../../kernel/ui/Kbd";
import { PluginAvatar } from "../../kernel/ui/PluginAvatar";
import { Shown } from "../../kernel/ui/Shown";
import { Loaded } from "../../kernel/ui/State";
import { EMPTY, KIND_WORDS, NO_CONVERSATION, OPEN, PARKED_MARK, READ_MS, waitedAgo } from "./words";

const FRESH = ["Tab", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"];
const LINK = "inline-flex shrink-0 items-center gap-1 text-meta font-semibold text-brand no-underline";

const toolOf = (row: Approval) => (row.tool ? shortTool(row.tool, row.plugin) : KIND_WORDS[row.kind ?? ""] || "a held call");
/** What a card is titled: `askTitle` (a private-data card by what it is, since the server's sentence for its rule is a paragraph and no help in a list; an install or a
 *  task by what it does, never by the one word its tool column holds). `titled` says the title is not the tool's own name, so the line under it names the tool. */
const titleOf = (row: Approval, plugins: Named[]) => askTitle(row, plugins);
/** Whether the line under the title names the tool: the title is not the tool's own name, and the card is a call to one (an install, a task or an endpoint holds a
 *  placeholder in its tool column, which is no help to anyone). */
const titled = (row: Approval) => (row.kind === "private_data" || row.rule === "private-data" || Boolean(row.sentence))
  && Boolean(row.tool) && (row.kind === undefined || row.kind === "plugin_tool" || row.kind === "other" || row.kind === "private_data");
/** Where a card came from. A background task's card says so by the same words the thread's card wears, so two cards for one file are told apart: the task's and the chat's own. */
const fromOf = (row: Approval) => (row.parked ? parkedTitle(row.parked)
  : row.parent_trace_id ? backgroundOf(row.run_title)
  : row.run_title || (row.session_id ? inChat(row.chat_title) : NO_CONVERSATION));

/** Where the card in front of you is kept, above the list, so a read that fails and is retried does not put the newest card in front. */
type Cursor = { chosen: number | null; setChosen: (id: number) => void; lastAt: { current: number } };

/** The plugin by the name its page gives it, or null for a card that belongs to none. */
const nameOf = (row: Approval, plugins: Named[]) => (row.plugin ? pluginName(row.plugin, plugins) : null);

/** The line under a call's name: the plugin, and the tool only where the name above it is the server's sentence and not the tool itself. */
function Under({ row, plugins }: { row: Approval; plugins: Named[] }) {
  return (
    <>
      {row.plugin ? <Shown text={nameOf(row, plugins)!} /> : null}{row.plugin && titled(row) ? " · " : null}
      {titled(row) ? <span className="font-mono"><Shown text={toolOf(row)} /></span> : null}
    </>
  );
}

/** The safety check's "can't tell what it does", the second line under a plain headline made from the call's own name (`askTitle`): the headline never stands alone for a call that could not be read. */
function Unclear({ row }: { row: Approval }) {
  const said = unclearLine(row);
  return said ? <span data-testid="unclear-line" className="mt-0.5 block text-meta font-semibold text-signal">{said}</span> : null;
}

function Item({ row, on, pick, plugins }: { row: Approval; on: boolean; pick: () => void; plugins: Named[] }) {
  /* A TAPPED CARD STAYS IN THE LIST and the count until its answer reads it off (the server still holds it for the four seconds of Undo): it is marked with what was
     tapped, so the row that is still there is not mistaken for one nobody has answered. */
  const held = useHeld(row.id);
  return (
    <li role="presentation" data-testid="queue-item" data-approval={row.id} className={`border-t border-line first:border-t-0 ${on ? "max-nav:hidden" : ""}`}>
      <button type="button" role="option" aria-selected={on} onClick={pick}
        className={`flex w-full cursor-pointer items-start gap-3 border-0 border-l-3 px-4 py-3.5 text-left active:bg-surface-3
                    ${on ? "border-l-brand bg-brand-soft" : "border-l-transparent bg-transparent hover:bg-surface-2"}`}>
        <PluginAvatar name={nameOf(row, plugins)} />
        <span className="min-w-0">
          <span className="line-clamp-2 block text-ui font-semibold text-fg [overflow-wrap:anywhere]"><Shown text={titleOf(row, plugins)} /></span>
          {row.plugin || titled(row) ? <span className="mt-0.5 block text-body text-fg-dim [overflow-wrap:anywhere]"><Under row={row} plugins={plugins} /></span> : null}
          <Unclear row={row} />
          <span data-testid="queue-meta" className="mt-1 block text-meta text-fg-dimmer">
            <Shown text={fromOf(row)} /> · <span className="tnum">{waitedAgo(row.requested_at)}</span>{row.expires_at ? <> · <Expires at={row.expires_at} className="tnum" /></> : null}{row.parked ? <> · <span data-testid="queue-parked">{PARKED_MARK}</span></> : null}{held ? <> · <span data-testid="queue-held" className="font-semibold text-fg">{held.words}</span></> : null}
          </span>
        </span>
      </button>
    </li>
  );
}

function Split({ rows, reload, cursor, plugins }: { rows: Approval[]; reload: () => void; cursor: Cursor; plugins: Named[] }) {
  const bare = useSingleKeys();
  /* The cards focus has moved to, each with the time from which a key may decide it. */
  const reading = useRef(new Map<number, number>());
  const frame = useRef<HTMLElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const follow = useRef(false);
  const picked = useRef<number | null>(null);
  const shown = useRef<number | null>(null);
  /* THE CARD IN FRONT OF YOU IS PINNED TO ITS ID: a card that arrives goes into the list and takes nothing from the one being read. Only
     when that card leaves (decided elsewhere, withdrawn, expired) does the next one, in its place in the list, come to the front. */
  const found = rows.findIndex((r) => r.id === cursor.chosen);
  const at = found >= 0 ? found : Math.min(cursor.lastAt.current, rows.length - 1);
  const row = rows[at]!;
  const turn = row.session_id ? `/chat/${encodeURIComponent(row.session_id)}` : null;

  /* The listener below reads what is current through this, set before paint, so it is never a render behind. */
  const live = useRef({ rows, at, choose: (_next: Approval) => {} });
  /* Focus follows the choice onto the card, so Y, T and N (the card's own keys) decide what is in front of you. */
  const choose = (next: Approval) => {
    reading.current.delete(next.id);
    if (next.id === live.current.rows[live.current.at]?.id) frame.current?.querySelector<HTMLElement>("[data-testid='approval-card']")?.focus();
    else { picked.current = next.id; follow.current = true; cursor.setChosen(next.id); }
  };
  useLayoutEffect(() => {
    live.current = { rows, at, choose };
    cursor.lastAt.current = at;
    if (cursor.chosen !== row.id) cursor.setChosen(row.id);
  });
  /* A card put in front of you by anything but your own J, K or click (the page just opened, the card you were on left, a read made
     again) is held for `READ_MS`, in a layout effect so no key lands between the commit and the hold. */
  useLayoutEffect(() => {
    const own = picked.current === row.id;
    picked.current = null;
    if (!own) reading.current.set(row.id, Date.now() + READ_MS);
    if (!own && shown.current !== null) follow.current = true;
    shown.current = row.id;
  }, [row.id]);
  useEffect(() => {
    list.current?.querySelector("[aria-selected='true']")?.scrollIntoView?.({ block: "nearest" });
    if (!follow.current) return;
    follow.current = false;
    frame.current?.querySelector<HTMLElement>("[data-testid='approval-card']")?.focus();
  }, [row.id]);

  /* The page's keys, on the window and before anything else sees them (the capture phase), while the single-key switch is on. J and K move.
   * Y, T and N press the button the card in front of you draws with that keycap (`aria-keyshortcuts`: a verb with no keycap, such as a
   * web offer's, is never pressed from here); inside the card its own handler does that, so only a key from elsewhere is pressed here, by
   * the button, which keeps every guard the button has (disabled, busy, a warning open). A card put in front of you without your J, K or
   * click ignores them until it has been read (`READ_MS`), unless you take a fresh action on it (Tab, an arrow key, a click). The hold is
   * read for the card the frame holds at the moment of the key (`data-approval`), not for a render's idea of it. */
  useEffect(() => {
    if (!bare) return;
    const keys = (e: globalThis.KeyboardEvent) => {
      const letter = e.key.toUpperCase();
      const t = e.target as HTMLElement;
      const card = Number(frame.current?.dataset.approval);
      if (FRESH.includes(e.key)) reading.current.delete(card);
      if (e.metaKey || e.ctrlKey || e.altKey || e.shiftKey || e.isComposing || e.getModifierState("CapsLock") || e.defaultPrevented
        || t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || document.querySelector("[role='dialog']")) return;
      if (e.key === "j" || e.key === "k") {
        e.preventDefault();
        const next = live.current.rows[live.current.at + (e.key === "j" ? 1 : -1)];
        if (next && !e.repeat) live.current.choose(next);
      } else if (letter.length === 1 && "YTN".includes(letter) && e.key === e.key.toLowerCase()) {
        const until = reading.current.get(card);
        if (until !== undefined && Date.now() < until) { e.preventDefault(); e.stopPropagation(); return; }
        if (e.repeat || frame.current?.contains(t)) return;
        frame.current?.querySelector<HTMLButtonElement>(`[data-testid='approval-verbs'] button[aria-keyshortcuts='${letter}']`)?.click();
      }
    };
    window.addEventListener("keydown", keys, true);
    return () => window.removeEventListener("keydown", keys, true);
  }, [bare]);

  /* The tap moves on at once, so A, A, A works through the queue while each decide is held; an Undo brings the owner back to that card,
     read already (it was their own act), with focus on it. The queue is read again once the answer is in. */
  const taken = (outcome: Promise<Outcome>) => {
    const next = rows[at + 1] ?? rows[at - 1];
    if (next) { follow.current = true; cursor.setChosen(next.id); }
    void outcome.then((how) => {
      if (how !== "undone") return;
      picked.current = row.id; follow.current = true; cursor.setChosen(row.id);
    });
  };
  const decided = (answered: Promise<unknown>) => void answered.then(reload, reload);
  return (
    <div className="grid items-start gap-4 nav:grid-cols-[minmax(0,21rem)_minmax(0,1fr)]">
      {/* A ceiling and a way to drain: twenty cards scroll inside the list, and the card in front of you stays where it is. On a phone
          the card sits under the list, so the ceiling is about three rows and the card is a short scroll away. */}
      {/* ON A PHONE THE CARD IN FRONT OF YOU IS NOT ALSO A ROW: it is drawn in full right under the list, so the list holds the others, and with no other it is not drawn at all. */}
      <ul ref={list} role="listbox" aria-label="waiting for you" className={`m-0 max-h-[60vh] max-nav:max-h-72 list-none overflow-y-auto rounded-card bg-surface p-0 shadow-rest ${rows.length === 1 ? "max-nav:hidden" : ""}`}>
        {rows.map((r) => <Item key={r.id} row={r} on={r.id === row.id} pick={() => choose(r)} plugins={plugins} />)}
      </ul>
      <div className="min-w-0 nav:sticky nav:top-4">
        <section ref={frame} aria-label="the card in front of you" data-testid="queue-detail" data-approval={row.id}
          onPointerDownCapture={() => reading.current.delete(row.id)}
          className="overflow-hidden rounded-card bg-surface shadow-rest">
          <header className="flex items-center gap-3 border-b border-line px-5 py-4">
            <PluginAvatar name={nameOf(row, plugins)} />
            <div className="min-w-0 flex-1">
              <h2 className="m-0 text-lead font-semibold text-fg [overflow-wrap:anywhere]"><Shown text={titleOf(row, plugins)} /></h2>
              <p className="m-0 text-body text-fg-dimmer [overflow-wrap:anywhere]">
                <Under row={row} plugins={plugins} />{row.plugin || titled(row) ? " · " : null}<Shown text={fromOf(row)} />{row.expires_at ? <> · <Expires at={row.expires_at} className="tnum" /></> : null}
              </p>
              <Unclear row={row} />
            </div>
            {turn ? <Link to={turn} className={LINK}>{mailOf(row)?.kind === "draft" ? OPEN.draft : OPEN.turn}<Icon name="chevron-right" size={12} /></Link> : null}
          </header>
          <div className="px-5 py-4"><ApprovalCard key={row.id} row={row} flat plugins={plugins} onTap={(_verb, outcome) => taken(outcome)}
            onDecided={(_verb, answered) => decided(answered)} /></div>
        </section>
        {bare ? (
          /* No keyboard on a phone, so no keys are offered there. */
          <p data-testid="queue-keys" className="m-0 mt-3.5 flex flex-wrap items-center gap-x-3.5 gap-y-1 text-meta text-fg-dimmer max-nav:hidden">
            <span className="inline-flex items-center gap-1"><Kbd>J</Kbd><Kbd>K</Kbd> move</span>
            {/* THE CARD'S OWN KEYS, the ones it answers to in the chat. An install is answered on its own
                page, where its whole card is drawn: they press nothing here, so they are not offered. */}
            {isInstallCard(row) ? null : <>
              <span className="inline-flex items-center gap-1"><Kbd>Y</Kbd> allow</span>
              <span className="inline-flex items-center gap-1"><Kbd>N</Kbd> don't allow</span>
            </>}
          </p>
        ) : null}
      </div>
    </div>
  );
}

export function Queue({ rows, filtered, clear, plugins, card }: { rows: Resource<Approval[]>; filtered: boolean; clear: () => void; plugins: Named[]; card?: number | null }) {
  /* A link that names a card (`?card=<id>`: Details on a morning card, the run page's See morning card) puts that card in front; the list is the rest. */
  const [chosen, setChosen] = useState<number | null>(card ?? null);
  const lastAt = useRef(0);
  /* The server lists oldest first; the page is newest first. */
  const newest = (all: Approval[]) => [...all].sort((a, b) => (b.requested_at ?? 0) - (a.requested_at ?? 0));
  return (
    <Loaded resource={rows} read="what needs you" skeleton={2} skeletonShape="card" filtered={filtered} onClear={clear}
      empty={filtered ? undefined : EMPTY}>
      {(all) => <Split rows={newest(all)} reload={rows.reload} cursor={{ chosen, setChosen, lastAt }} plugins={plugins} />}
    </Loaded>
  );
}
