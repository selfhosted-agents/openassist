/* Memory › Notes: the memory folder itself, as files. The tree is `GET /memory/notes` (MEMORY.md, then the days newest first, then people,
 * then areas), grouped as the folder is; search is `GET /memory/search` (its notes half). A note opens read-only (`GET /memory/notes/{path}`);
 * Edit writes it whole with the sha it was read at (`PUT`, a 409 when it moved since), and Delete asks first and names that sha too
 * (`DELETE ?sha=`). Every write is audited and undoable from History. MEMORY.md cannot be deleted; the route says so.
 *
 * SEALED AREAS FOLLOW THE FACTS TAB'S RULE: sealing keeps an area out of other chats, not out of the owner's sight, so its note is listed and
 * opens here, marked Sealed, as its facts are on Facts (`GET /memory/areas`). */
import { useEffect, useRef, useState, type RefObject } from "react";

import { api, ApiError } from "../../kernel/lib/api";
import { useRevision } from "../../kernel/lib/stream";
import { useNarrow } from "../../kernel/lib/useNarrow";
import { useResource } from "../../kernel/lib/useResource";
import { Button, Pill } from "../../kernel/ui/kit";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Loaded } from "../../kernel/ui/State";
import { useRoster } from "../../kernel/ui/claims/roster";

import { useMemory } from "./context";

type NoteRow = { path: string; bytes: number; modified_ms: number };
type Note = { path: string; text: string; sha256: string | null };
type Hit = { path: string; title: string; excerpt: string };

export const NOTES = {
  help: "The files memory is kept in. Open one to read it; edits and deletes are recorded in History and can be undone.",
  search: "Search notes", empty: "No notes yet.", noHit: "No note matches.",
  groups: { top: "Main", days: "Days", people: "People", areas: "Areas" } as Record<string, string>,
  sealed: "Sealed", pick: "Pick a note to read it.",
  edit: "Edit", save: "Save", cancel: "Cancel", del: "Delete", close: "Close",
  ask: (path: string) => `Delete ${path}? You can bring it back from History.`, yes: "Delete it", keep: "Keep it",
  saved: "Saved.", deleted: (path: string) => `${path} was deleted.`,
  moved: "This note changed since you opened it, so nothing was written. Close it and open it again.",
} as const;

/** `memory/people/alex.md` → people; `memory/2026-01-15.md` → days; `MEMORY.md` → top. */
export const groupOf = (path: string): string =>
  path.startsWith("memory/people/") ? "people" : path.startsWith("memory/areas/") ? "areas" : path.startsWith("memory/") ? "days" : "top";
const href = (path: string) => `/memory/notes/${path.split("/").map(encodeURIComponent).join("/")}`;
const nameOf = (path: string) => path.split("/").pop()!.replace(/\.md$/, "");

export default function Notes() {
  const { version, changed, say } = useMemory();
  const revision = useRevision("memory");
  const tree = useResource<{ notes: NoteRow[] }>(() => api("/memory/notes"), [version, revision]);
  const areas = useRoster("area");
  const sealed = new Set((areas.data ?? []).filter((a) => a.sealed).map((a) => a.name));
  const [q, setQ] = useState("");
  const hits = useResource<{ notes: Hit[] } | null>(() => (q.trim() ? api(`/memory/search?${new URLSearchParams({ q: q.trim() })}`) : Promise.resolve(null)), [q]);
  const [open, setOpen] = useState<string | null>(null);
  /* ONE COLUMN PUTS THE NOTE UNDER THE LIST, off the screen: each tap brings it into view and moves focus to it, and Close goes back to the row. Beside the list nothing moves. */
  const narrow = useNarrow();
  const [taps, setTaps] = useState(0);
  const tapped = useRef<string | null>(null);
  const opened = useRef<HTMLElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const searchBox = useRef<HTMLInputElement>(null);
  /* THE ROW IS FOUND BY ITS PATH WHEN CLOSE IS PRESSED, not kept: a search result and a grouped row are different buttons, so the one tapped may be gone by then. With no row for it, focus goes to the search box. */
  const back = () => {
    const rows = Array.from(list.current?.querySelectorAll<HTMLButtonElement>("button[data-path]") ?? []);
    (rows.find((b) => b.dataset.path === tapped.current) ?? searchBox.current)?.focus();
  };
  useEffect(() => {
    if (!taps || !narrow) return;
    opened.current?.scrollIntoView?.({ block: "start" });
    opened.current?.focus({ preventScroll: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- a tap moves the page; a window made narrow does not
  }, [taps]);

  const isSealed = (path: string) => groupOf(path) === "areas" && sealed.has(nameOf(path));
  const row = (path: string, sub?: string) => (
    <li key={path} className="border-t border-line first:border-t-0">
      <button type="button" data-path={path} aria-current={open === path || undefined} onClick={() => { tapped.current = path; setOpen(path); setTaps((n) => n + 1); }}
        className="flex min-h-11 w-full items-center gap-2 border-0 bg-transparent px-4 py-2 text-left text-fg hover:bg-surface-2 aria-[current=true]:bg-surface-2">
        <span className="min-w-0 flex-1">
          <span className="block truncate font-mono text-body">{path}</span>
          {sub ? <span className="block truncate text-meta text-fg-dim">{sub}</span> : null}
        </span>
        {isSealed(path) ? <Pill>{NOTES.sealed}</Pill> : null}
      </button>
    </li>
  );
  return (
    <div className="grid items-start gap-5 nav:grid-cols-[minmax(0,18rem)_minmax(0,1fr)]">
      <div ref={list}>
        <p className="m-0 mb-3 text-body text-fg-dim">{NOTES.help}</p>
        <label className="sr-only" htmlFor="notes-q">{NOTES.search}</label>
        <input id="notes-q" ref={searchBox} type="search" className="input mb-3 min-h-11 w-full sm:min-h-0" placeholder={NOTES.search} value={q} onChange={(e) => setQ(e.target.value)} />
        {q.trim() ? (
          <Loaded resource={hits} skeleton={3}>{(got) => (got?.notes.length
            ? <ul aria-label="search results" className="card m-0 list-none overflow-hidden p-0">{got.notes.map((h) => row(h.path, h.excerpt))}</ul>
            : <p className="m-0 text-body text-fg-dimmer">{NOTES.noHit}</p>)}</Loaded>
        ) : (
          <Loaded resource={tree} skeleton={6}>{(got) => {
            if (!got.notes.length) return <p className="m-0 text-body text-fg-dimmer">{NOTES.empty}</p>;
            const groups = ["top", "days", "people", "areas"].map((g) => [g, got.notes.filter((n) => groupOf(n.path) === g)] as const).filter(([, rows]) => rows.length);
            return (
              <div className="grid gap-4">
                {groups.map(([g, rows]) => (
                  <section key={g} aria-label={NOTES.groups[g]}>
                    <h3 className="m-0 mb-2 text-ui font-semibold text-fg-dim">{NOTES.groups[g]}<span className="ml-2 font-normal text-fg-dimmer tnum">{rows.length}</span></h3>
                    <ul className="card m-0 list-none overflow-hidden p-0">{rows.map((n) => row(n.path))}</ul>
                  </section>
                ))}
              </div>
            );
          }}</Loaded>
        )}
      </div>
      {open ? <Opened key={open} at={opened} path={open} sealed={isSealed(open)} close={() => { setOpen(null); if (narrow) back(); }}
        gone={(path) => { setOpen(null); changed(); tree.reload(); say({ text: NOTES.deleted(path) }); }}
        wrote={() => { changed(); say({ text: NOTES.saved }); }} />
        : <p className="m-0 text-body italic text-fg-dimmer">{NOTES.pick}</p>}
    </div>
  );
}

function Opened({ at, path, sealed, close, gone, wrote }: { at: RefObject<HTMLElement | null>; path: string; sealed: boolean; close: () => void; gone: (path: string) => void; wrote: () => void }) {
  const note = useResource<Note>(() => api<Note>(href(path)), [path]);
  const [draft, setDraft] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [bad, setBad] = useState<string | null>(null);
  const refused = (e: unknown) => setBad(e instanceof ApiError && e.status === 409 ? NOTES.moved : errorText(e));
  const save = (doc: Note) => {
    setBusy(true); setBad(null);
    api(href(path), { method: "PUT", body: { text: draft, expected_sha256: doc.sha256 } })
      .then(() => { setDraft(null); note.reload(); wrote(); }).catch(refused).finally(() => setBusy(false));
  };
  const remove = (doc: Note) => {
    setBusy(true); setBad(null);
    api(`${href(path)}?${new URLSearchParams({ sha: doc.sha256 ?? "" })}`, { method: "DELETE" })
      .then(() => gone(path)).catch((e: unknown) => { refused(e); setAsking(false); }).finally(() => setBusy(false));
  };
  return (
    <section ref={at} tabIndex={-1} aria-label={path} className="card scroll-mt-4 p-4">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <h3 className="m-0 min-w-0 flex-1 truncate font-mono text-lead text-fg">{path}</h3>
        {sealed ? <Pill>{NOTES.sealed}</Pill> : null}
        <Button ghost size="xs" onClick={close}>{NOTES.close}</Button>
      </div>
      <Loaded resource={note} skeleton={6}>{(doc) => (
        <>
          {draft === null
            ? <pre className="m-0 max-h-[60vh] overflow-auto whitespace-pre-wrap text-body text-fg [overflow-wrap:anywhere]">{doc.text}</pre>
            : <textarea aria-label={`Edit ${path}`} className="input min-h-80 w-full font-mono text-body" value={draft} onChange={(e) => setDraft(e.target.value)} />}
          <Said text={bad} bad plain />
          <div className="mt-3 flex flex-wrap items-center gap-2">
            {draft === null ? (
              asking ? (
                <>
                  <span className="text-ui text-fg-dim">{NOTES.ask(path)}</span>
                  <Button tone="stop" busy={busy} onClick={() => remove(doc)}>{NOTES.yes}</Button>
                  <Button ghost onClick={() => setAsking(false)}>{NOTES.keep}</Button>
                </>
              ) : (
                <>
                  <Button onClick={() => { setBad(null); setDraft(doc.text); }}>{NOTES.edit}</Button>
                  {/* MEMORY.md is the folder's head; the route refuses to delete it, so it is not offered. */}
                  {path === "MEMORY.md" ? null : <Button tone="stop" line onClick={() => { setBad(null); setAsking(true); }}>{NOTES.del}</Button>}
                </>
              )
            ) : (
              <>
                <Button primary busy={busy} disabled={draft === doc.text} title="Change something first" onClick={() => save(doc)}>{NOTES.save}</Button>
                <Button ghost onClick={() => { setDraft(null); setBad(null); }}>{NOTES.cancel}</Button>
              </>
            )}
          </div>
        </>
      )}</Loaded>
    </section>
  );
}
