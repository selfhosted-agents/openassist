/* The Chats pane, as the prototype draws it: the list of conversations beside the thread. Recent groups them as Pinned, Folders and
 * then by age (Today, Yesterday, This week, Older), each group foldable and the fold kept; Spaces groups them by the space each is
 * filed under. A conversation shows the last line of its last answer under its name, and a fork sits under its parent. Searching
 * lists what matched, titles and message text both.
 *
 * Titles are the first line of what you said (`core/sessions/titles.py` derives them, no model call), never a model's guess. The
 * verbs on one conversation (pin, file, fork, rename, delete) are its thread menu's, in the head (`ThreadMenu.tsx`); only a
 * folder's own are on its row.
 *
 * There is no Topics view (a second way to sort the same list): Recent and Spaces are the two.
 *
 * THE SHELL'S PANE (chat declares `pane` in `surfaces/index.ts`), and on a phone the page's own list: `/chat` with nothing open
 * draws this component in the page, where the pane has closed. It asks `usePaneOpen()` whether there is room to be a list, and the
 * shell owns the width. A pane that has a stub draws the strip that still says whether anything is running while shut; chat
 * declares none, so its closed pane draws nothing the owner can see.
 */
import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { rememberTitles } from "../../kernel/lib/chatName";
import { useRevision } from "../../kernel/lib/stream";
import { useSpaces } from "../../kernel/lib/spaces";
import { useResource } from "../../kernel/lib/useResource";
import { usePaneOpen } from "../../kernel/shell/PaneShell";
import { Icon } from "../../kernel/ui/Icon";
import { Seg } from "../../kernel/ui/Seg";
import { Loaded, Skeleton } from "../../kernel/ui/State";
import { ChatFolders, type Folder } from "./ChatFolders";
import { ChatGroup } from "./ChatGroup";
import { ChatRows } from "./ChatRow";
import { bySpace, flat, recent, withPinned, type Group } from "./chatGroups";
import { useFolded } from "./collapsed";
import { NewChat } from "./NewChat";
import { readPinned } from "./openNew";
import { activeSession, LiveMark, worthListing } from "./SessionRow";
import type { LiveState, SessionRow } from "../../kernel/lib/turntypes";

type View = "recent" | "spaces";

/** The most chats one search brings back (`GET /sessions` answers 50 unless asked for more): a list that long is a cut, and says so. */
const SEARCH_CAP = 50;

export function SessionRail({ page = false }: {
  /** Drawn as the page (a phone's `/chat`), inside the room's own padding, rather than as the pane. */
  page?: boolean;
} = {}) {
  const { pathname } = useLocation();
  const active = activeSession(pathname);
  const collapsed = !usePaneOpen();
  const revision = useRevision("sessions");
  const [search, setSearch] = useState("");
  const [view, setView] = useState<View>("recent");
  const [shut, fold] = useFolded();
  const query = search.trim();
  const list = useResource<SessionRow[]>(() => {
    const page = api<SessionRow[]>("/sessions?spoken_in=true&overhead=false"
      + (active ? `&keep=${encodeURIComponent(active)}` : "")
      + (query && !collapsed ? `&q=${encodeURIComponent(query)}` : ""));
    if (query || collapsed) return page;
    // THE PINNED ONES ARE THEIR OWN READ, every one of them: the page is the newest fifty, and a pinned chat older than those is still pinned.
    return Promise.all([page, readPinned()]).then(([rows, held]) => (Array.isArray(rows) ? withPinned(rows, held) : rows));
  }, [revision, active, query, collapsed]);
  /* WHAT EACH CHAT IS CALLED, for the head of one being opened: it keeps the name while its own read is on its way (`chatName.rememberTitles`). */
  useEffect(() => { if (Array.isArray(list.data)) rememberTitles(list.data); }, [list.data]);
  /* THE CHATS THIS LIST LEAVES OUT ON PURPOSE: one a driven browser or a test started is the machine's (`kernel/lib/attribution.ts`), and
     `overhead=false` keeps it out. An empty list then says why and where they are, rather than "No conversations yet" over chats that exist.
     Asked only after the list has loaded empty (not on every refresh of a list that has rows), and the list stays in its loading state until it answers. */
  const loadedEmpty = !collapsed && !query && !list.error && Array.isArray(list.data) && worthListing(list.data, active).length === 0;
  const machine = useResource<SessionRow[] | null>(
    () => (loadedEmpty ? api<SessionRow[]>("/sessions?spoken_in=true&overhead=true&limit=1") : Promise.resolve(null)),
    [loadedEmpty ? list.data : null]);
  const machineUnanswered = loadedEmpty && machine.data === null && !machine.error;
  const folders = useResource<Folder[]>(() => api<Folder[]>("/chat-folders").then((found) => {
    if (!Array.isArray(found)) throw new Error("the answer was not a list of folders");
    return found;
  }), [revision]);
  const spaces = useSpaces();
  /* A CHAT OPENED BY A LINK (Today, a card, the address bar) IS BROUGHT INTO VIEW in the list, once per chat: a list left at the top, or wherever it was, shows other chats beside the one on screen.
     `nearest` moves nothing when its row is already seen, and the list being read again (a revision) never scrolls it back from where the owner went. */
  const nav = useRef<HTMLElement>(null);
  const shown = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (!active || shown.current === active || !list.data) return;
    const row = nav.current?.querySelector<HTMLElement>('[aria-current="page"]');
    if (!row) return;
    shown.current = active;
    row.scrollIntoView?.({ block: "nearest" });
  }, [active, list.data]);
  const [failed, setFailed] = useState<string | null>(null);
  const said = (what: string) => (error: unknown) =>
    setFailed(`${what} — ${error instanceof Error ? error.message : String(error)}`);

  const anyLive: LiveState | null =
    (list.data || []).some((row) => row.live === "paused") ? "paused"
      : (list.data || []).find((row) => row.live)?.live || null;

  if (collapsed) {
    return (
      <div className="h-full min-h-0 overflow-y-auto flex flex-col
                       items-center gap-2 py-3 px-1.5">
        {failed ? (
          <p role="alert" className="font-mono text-micro text-stop text-center leading-tight">
            {failed}
          </p>
        ) : null}
        {anyLive ? (
          <div className="shrink-0 py-1" data-testid="rail-strip-live">
            <LiveMark state={anyLive} compact />
          </div>
        ) : null}
      </div>
    );
  }

  const heading = (group: Group) => (
    <ChatGroup key={group.key} name={group.label} count={view === "spaces" ? group.count : undefined} shut={shut(group.key)}
      onToggle={() => fold(group.key, shut(group.key))}>
      <ChatRows rows={group.rows} active={active} />
    </ChatGroup>
  );

  const body = (found: SessionRow[]) => {
    const listed = worthListing(found, active);
    if (query) {
      return (
        <section>
          <p className="mx-2 mb-1 mt-3 text-eyebrow font-bold uppercase tracking-wide text-fg-dimmer" role="status">
            {listed.length} result{listed.length === 1 ? "" : "s"}
          </p>
          {found.length >= SEARCH_CAP ? <p className="mx-2 mb-1 mt-0 text-meta text-fg-dimmer" data-testid="search-capped">{`Showing the newest ${SEARCH_CAP}. Type more to narrow it.`}</p> : null}
          <ChatRows rows={flat(listed)} active={active} />
        </section>
      );
    }
    if (view === "spaces") {
      const names = (spaces.rows ?? []).map((row) => row.name);
      const titles = new Map((spaces.rows ?? []).map((row) => [row.name, row.title]));
      return (
        <>
          {spaces.error ? <p role="alert" className="mx-2 mt-3 text-meta text-stop">The spaces could not be read.</p> : null}
          {bySpace(listed, names).map((group) => heading({ ...group, label: titles.get(group.label) ?? group.label }))}
        </>
      );
    }
    const { pinned, ages } = recent(listed);
    return (
      <>
        {pinned ? heading(pinned) : null}
        <ChatFolders folders={folders.data ?? []} unreadable={folders.error !== null} active={active} shut={shut} fold={fold}
          reload={folders.reload} onError={said} />
        {ages.map(heading)}
      </>
    );
  };

  return (
    <div className="h-full min-h-0 flex flex-col">
      <div className={`shrink-0 flex flex-col gap-2.5 pt-3.5 pb-2 ${page ? "" : "px-3.5"}`}>
        <div className="flex items-center gap-2">
          {/* Focus lands here when the owner goes back to the list (`Chat.tsx`), so it is a target and not a tab stop. */}
          <h2 tabIndex={-1} data-chats-title className="m-0 flex-1 text-title font-semibold text-fg">Chats</h2>
          <NewChat />
        </div>
        {failed ? (
          <p className="m-0 text-meta text-stop" role="alert">{failed}</p>
        ) : null}
        <label className="relative block">
          <Icon name="search" size={14}
            className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-fg-dimmer" />
          <input type="search" value={search} aria-label="Search chats"
            placeholder="Search all chats"
            onChange={(event) => setSearch(event.target.value)}
            className="h-9 w-full rounded-in border border-line-hi bg-surface pl-8 pr-2 text-ui text-fg
                       placeholder:text-fg-dimmer
                       focus-visible:outline focus-visible:outline-2 focus-visible:outline-line-hi" />
        </label>
        <div className="[&_.seg]:flex [&_.seg]:w-full [&_.seg_button]:flex-1">
          <Seg label="Organize by" value={view} onChange={setView}
            options={[{ key: "recent", label: "Recent" }, { key: "spaces", label: "Spaces" }]} />
        </div>
      </div>
      <nav ref={nav} aria-label="Chat list" className={`flex-1 min-h-0 overflow-y-auto pb-5 flex flex-col ${page ? "" : "px-2"}`}>
        {machineUnanswered ? <Skeleton /> : <Loaded resource={list}
          isEmpty={(found) => worthListing(found, active).length === 0}
          filtered={Boolean(query)}
          onClear={() => setSearch("")}
          empty={query
            ? { title: `Nothing matches "${query}".`,
                hint: "Titles and message text are both searched." }
            : Array.isArray(machine.data) && machine.data.length > 0
              ? { title: "None of your conversations yet.",
                  hint: "Chats started by an automated browser or a test are kept out of this list. Activity lists every turn that ran.",
                  action: <Link to="/activity/runs" className="text-brand no-underline hover:underline">Open Activity</Link> }
              : { title: "No conversations yet.", hint: "Send your first message to start one." }}>
          {body}
        </Loaded>}
      </nav>
    </div>
  );
}
