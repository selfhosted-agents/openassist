/* The shell: one nav, one outlet, one stream.
 *
 * The rail is the whole nav; a room with a list gets it as a resizable pane beside the
 * outlet (`PaneShell`). The connection banner sits in normal flow at the top of the content
 * column, readable on every screen including the one that has stopped answering, and never
 * covering content.
 */
import { lazy, Suspense, type CSSProperties, type ReactNode } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";

import { NeedsYouProvider, useNeedsYou } from "../lib/needsyou";
import { useSpaces } from "../lib/spaces";
import { useDocumentTitle, useEnvStamp } from "../lib/stream";
import { ErrorBoundary } from "../ui/ErrorBoundary";
import { ViewProvider } from "../ui/kit";
import { Skeleton } from "../ui/State";
import { VIEWS } from "../../surfaces";
import { BackLink } from "./BackLink";

import { LinkBanner } from "./LinkBanner";
import { PaneShell } from "./PaneShell";
import { PANE_LIMITS, setPaneWidth, usePaneWidths } from "../lib/panePrefs";
import { Splitter } from "../ui/Splitter";
import { RAIL_MAX, RAIL_MIN } from "./columns";
import { useShellLayout } from "./useShellLayout";
import { PaletteHost } from "./Palette";
import { TabBar, TopBar } from "./PhoneBars";
import { Rail } from "./Rail";
import { ShellCommands } from "./ShellCommands";
import { CommandProvider } from "./commands";
import { StopBar } from "./StopBar";
import { PresenceAsk } from "./PresenceAsk";
import { SaidToast } from "./SaidToast";
import { UndoToast } from "./UndoToast";
import { SessionRail } from "../../surfaces/chat/SessionRail";
import { TurnProvider } from "../lib/TurnStore";
import type { PaneKind } from "../../contract/manifest";
import { doorOf, roomPath, viewOf } from "./nav";
import { useTabs } from "./tabs";
import { Home } from "./Home";
import { narrowColumn, wideColumn } from "./column";
import { MOVED, REDIRECTS, RETIRED } from "./routes";

/** A whole subtree that changed address, carrying the tail across.
 *
 *  `<Navigate>` alone takes a fixed destination, so a row for `/x` would land every `/x/...`
 *  link on one fixed page and quietly discard which note or which graph the reader had asked
 *  for. That is the silent-wrong-render this codebase treats as worse than a 404 — the link
 *  works, and takes you somewhere else.
 *
 *  `replace`, like every other redirect here: the old address is not a place, and leaving it
 *  in history means the back button walks the reader through the rename. */
function MovedTo({ from, to }: { from: string; to: string }) {
  const { pathname, search, hash } = useLocation();
  return <Navigate to={to + pathname.slice(from.length) + search + hash} replace />;
}

/* THE WORKING TRAY: lazy, because the pill and its reads are not worth first-screen bytes. */
const Tray = lazy(() => import("./Tray"));
/* A BACKGROUND RESULT SAID ON ANY PAGE when the tab is hidden (`BackgroundNotices.tsx`): lazy for the same reason. */
const BackgroundNotices = lazy(() => import("./BackgroundNotices"));

export function App() {
  useEnvStamp();
  return <NeedsYouProvider><AppBody /></NeedsYouProvider>;
}

function AppBody() {
  useDocumentTitle(useNeedsYou() ?? 0);
  /* TurnProvider OUTSIDE the router: a chat turn outlives the screen that started it, so its
     state cannot live in a component the router unmounts.

     CommandProvider INSIDE it, because the shell's own verbs include "stop everything",
     which is a question about the turn store — and OUTSIDE the routed outlet, because the
     palette is reachable from every screen and a registry the router unmounts is a palette
     that empties on navigation. */
  return (
    <TurnProvider><CommandProvider>
      <Shell />
    </CommandProvider></TurnProvider>
  );
}

/** The kind -> component map, and the ONLY place React re-enters the pane decision.
 *
 *  A view declares `pane: { label, list }` (`contract/manifest.ts`) and this resolves the
 *  KIND: a node cannot live in a manifest without dragging React, and every pane's chunk,
 *  into first paint. The shell still owns the width, the edge and the toggle, which is why
 *  the pane is the shell's and not a component each view supplies — one resizable thing on
 *  every screen, behaving the same way. A map entry nothing sets is a permission granted by
 *  nobody.
 */
const PANES: Record<PaneKind, ReactNode> = {
  sessions: <SessionRail />,
};

function Shell() {
  const location = useLocation();
  /* Declared by the view, resolved here. One lookup, and the same `viewOf` walk the rail
     and the back link use — three surfaces that must agree about which view owns a URL,
     all asking one function. */
  const view = viewOf(location.pathname, VIEWS);
  const pane = view?.pane && !view.pane.hideOn?.some((p) => new RegExp(p).test(location.pathname))
    ? { label: view.pane.label, list: PANES[view.pane.list], stub: view.pane.stub }
    : null;
  /* THE DOOR THIS URL IS INSIDE, and the bar it declares. Walked here rather than in
     `Page`, because `ui/` may not import `views/` and because this walk already exists for
     the rail and the back link — a fourth copy is a fourth answer to the same question. */
  const room = roomPath(location.pathname, location.search);
  const door = doorOf(room, VIEWS);
  const doorTabs = useTabs(door?.id);
  /* SOLVED ONCE, HERE: the shell owns the viewport, so the shell asks. */
  const layout = useShellLayout(!!pane?.stub);
  /* THE DRAGGED WIDTHS (`panePrefs`): the rail's and the chat column's are CSS variables on the shell, so `Rail.tsx`, the thread and the
     composer read the one number; the list's is the solver's (`useShellLayout`). */
  const widths = usePaneWidths();
  /* READ ONCE for the three that name a space: the rail, the phone's tab and ⌘K. */
  const spaces = useSpaces();

  /* The routed view, built once and rendered by whichever shape the room takes; a second
     copy would be two route tables one edit apart. */
  const outlet = (
    <Routes>
      {/* `nested` views own sub-routes and are mounted `path/*`; flat ones are mounted
          exactly, so `/audit/whatever` reaches `NotFound` below instead of quietly
          rendering the audit index with the rest of the URL discarded. */}
      {VIEWS.map((view) => (
        <Route key={view.id}
          path={view.path === "/" ? "/" : view.nested ? `${view.path}/*` : view.path}
          /* The boundary is PER VIEW rather than around the whole outlet, so a throw takes
             one screen down instead of the shell. Views that are not lazy never suspend, so
             the fallback below costs them nothing. */
          element={
            /* A SECOND boundary, around the routed view only. The one in main.tsx wraps
               <StreamProvider><App /></StreamProvider> and is the only other, so a throw in
               any single view would unmount the rail and every other route with it. This
               turns "the app is gone" into "this panel is gone"; `where` names the screen
               so the beacon records which. */
            <ErrorBoundary where={`view:${view.id}`}>
              {/* THE FALLBACK DRAWS NO HEADING. A `<Page title={view.title}>` fallback would
                  paint the PLAIN header for a room that is about to render the band, so
                  every lazy room would draw a heading at one height and move it the instant
                  its chunk landed — a heading that arrives and then shifts is worse
                  than one that arrives once, because the eye has already gone to it. It would
                  also make a suite that waits on `main h1` call a half-painted room "ready".

                  A skeleton with no title still says the one thing a fallback is for: this
                  is loading, and the shape it will take. A view that never arrives fails the
                  wait, which is what "hung" should look like. */}
              <Suspense fallback={<div className="py-4"><Skeleton /></div>}>
                <view.Component />
              </Suspense>
            </ErrorBoundary>
          } />
      ))}
      {/* `/` is where a fresh stack opens its first-run steps and any other opens Today; it is a route rather than a redirect row because it has to ask. */}
      <Route path="/" element={<Home />} />
      {Object.entries(REDIRECTS).map(([from, to]) => (
        <Route key={from} path={from} element={<Navigate to={to} replace />} />
      ))}
      {/* A retired subtree drops its tail: `/data/note/91` lands on `/memory`, the door itself,
          and not on a note. Mounted `from/*` so the same row also carries the bare prefix — a
          splat matches an empty tail. `MOVED` rows below keep the tail instead. */}
      {RETIRED.map(({ from, to }) => (
        <Route key={`retired:${from}`} path={`${from}/*`} element={<Navigate to={to} replace />} />
      ))}
      {MOVED.map(({ from, to }) => (
        <Route key={from} path={`${from}/*`} element={<MovedTo from={from} to={to} />} />
      ))}
      <Route path="*" element={<NotFound path={location.pathname} />} />
    </Routes>
  );

  /* A flow of its own is drawn alone: the first-run steps have no rail to wander off by, and the shell's bars would say "Today" over a screen that is not it. */
  /* The password sheet is mounted here too: a bare flow (the first-run steps once their grace has ended) can meet a route that asks. */
  if (view?.bare) return <ViewProvider view={view} tabs={[]} room={undefined}>{outlet}<PresenceAsk /></ViewProvider>;

  return (
    <>
    {/* THE SKIP LINK, first in the tab order: the rail, the tab bar and the top bar are a dozen stops before the page, on every page. It is seen only while it has focus, and
        it moves focus to the room (`<main>`, which takes focus without being a stop) rather than to a hash, so the address does not change and Back does not have a step to undo. */}
    <a href="#main" data-testid="skip-link"
      onClick={(event) => { event.preventDefault(); document.getElementById("main")?.focus(); }}
      className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-[60] focus:rounded-in focus:bg-brand focus:px-3.5 focus:py-2 focus:text-ui focus:font-semibold focus:text-brand-ink focus:no-underline">
      Skip to content
    </a>
    {/* THE SHELL IS THE VIEWPORT AND NOTHING IN IT CAN MAKE THE PAGE TALLER: it is as high as the window, clips what overflows it, and is the box every absolutely placed child with no nearer
        positioned parent is placed against. Without that, a hidden label (`sr-only`) far down a long list took the page as its box, the document grew, and sending a message scrolled the whole window. */}
    <div className="relative flex h-full min-h-0 overflow-hidden"
      style={{ "--rail-w": `${layout.rail || widths.rail}px`, "--thread-w": `${widths.thread}px` } as CSSProperties}>
      {/* Outside the outlet and outside the router, for the same reason `TurnProvider` is:
          the run outlives the screen, so the control that ends it has to as well. */}
      <StopBar />
      {/* Renders nothing. It registers the shell's rows — every door, every named tab, and
          the verbs — into the palette's registry, and it is a component rather than a
          module-level list because some of those rows are questions about right now (is
          anything running) that only a hook can answer. */}
      <ShellCommands spaces={spaces.rows} />
      {/* ⌘K, mounted once: the rail's foot and the phone's top bar are only buttons for it. */}
      <PaletteHost />
      <Rail views={VIEWS} spaces={spaces} />
      <Splitter label="Resize navigation" controls="rail-nav" value={layout.rail || widths.rail} min={RAIL_MIN} max={RAIL_MAX}
        reset={PANE_LIMITS.rail.default} onChange={(width, done) => setPaneWidth("rail", width, done)} />
      {/* The right edge clears a notch in landscape (`viewport-fit=cover`); the rail clears the left. */}
      <div className="flex-1 min-w-0 flex flex-col h-full pr-[env(safe-area-inset-right)]">
        <TopBar />
        {/* THE ROOM, in two shapes.

            A room with a pane gets its list BESIDE the work rather than above it. Everywhere
            else it is the plain column; those rooms do not want a list.

            ONE `<main>`, not one per branch: a landmark whose classes depend on which room
            you are in is a layout with two answers to the same question.

            Both shapes keep the scroll where the widget is: the pane and the content column
            each own theirs inside `PaneShell`, and the shell refuses to be the scroller of
            last resort — the one criterion that survived measurement in
            `ux-without-a-designer`. */}
        {(() => {
          /* A flex COLUMN, so a view may ask to fill it (`Page fill`) instead of only ever
             flowing down it. Without that, a screen whose own child wants to scroll — a
             transcript above a composer — has no resolved height to be a fraction of. */
          const main = (
            /* The measure ceiling lives on the shell, deliberately: only the shell owns the viewport. */
            <main id="main" tabIndex={-1} className="flex-1 min-w-0 min-h-0 flex outline-none max-[1325px]:flex-col">
              {/* THE MEASURE CEILING. Content stops growing at `--measure-max` and centres;
                  extra width above it becomes gutters. Without a ceiling a single card runs thousands of pixels wide
                  at 3840px and a line of chat runs the full screen. */}
              <div className={`flex-1 min-w-0 min-h-0 overflow-y-auto room-pad ${pane ? "room-tight" : ""} py-[var(--room-pad-y)]
                              max-nav:pb-[calc(var(--room-pad-y)+var(--tabbar-h)+var(--hold-h,0px)+env(safe-area-inset-bottom))]
                              max-nav:scroll-pb-[calc(var(--tabbar-h)+env(safe-area-inset-bottom))]
                              flex flex-col [scrollbar-gutter:stable]
                              w-full max-w-[var(--measure-max)] mx-auto`}>
                {/* The working tray: the dock in the rail's foot, its panel, and the phone's button in the top bar (`PhoneBars`). Nothing of it is in this
                    column's flow, so its loading holds no room here: a placeholder that did pushed the page down 32 px and pulled it back up once the
                    chunk came, on every phone load. */}
                <Suspense fallback={null}><Tray /></Suspense>
                <Suspense fallback={null}><BackgroundNotices /></Suspense>
                {/* THE CONNECTION, IN WORDS, first: a strip over the top of the column that holds no room, so a slow load never pushes the page
                    down, and never over the composer at the foot (`LinkBanner`). */}
                <LinkBanner />
                {/* Above the routed view: the way OUT is a property of where you are, not
                    of which component happens to be mounted there. Renders nothing on the
                    doors, which need none. */}
                {/* THE PAGE COLUMN, the prototype's: centred, 976 px of content, and about 700 for the pages it draws narrow (Today, a task,
                    Advanced, an address that is not a page). The crumb and the page sit in it together, so they line up. A page that fills
                    (a chat, a transcript) is a flex child of it and still gets the height. */}
                {/* IT CLAMPS TO THE COLUMN ONLY WHERE A ROOM FILLS IT (a conversation above its composer, the Chats list). Everywhere else it is as tall as the page: a clamped wrapper
                    leaves a taller page overflowing it, and the column's bottom padding (the clearance for the fixed tab bar) never joins the scroll, so the last row of a long page
                    would sit under the bar. */}
                <div className={`mx-auto flex w-full flex-1 flex-col ${pane ? "min-h-0" : ""} ${narrowColumn(location.pathname) || !view ? "max-w-[var(--page-narrow)]" : wideColumn(location.pathname) ? ""
                  /* A CHAT'S COLUMN IS AS WIDE AS ITS DRAGGED THREAD, never narrower than a page. */
                  : /^\/chat(\/|$)/.test(location.pathname) ? "max-w-[max(var(--page-w),calc(var(--thread-w)+3rem))]" : "max-w-[var(--page-w)]"}`}>
                  <BackLink pathname={room} views={VIEWS} />
                  {/* The same resolved view, handed DOWN this time. `Page` needs the row to
                      know which manual page its `?` opens, and `ui/` may not import the
                      registry — so the shell, which has the answer already, supplies it.
                      Renders no DOM. */}
                  <ViewProvider view={view} tabs={doorTabs} room={door?.title.toLowerCase()}>
                    {outlet}
                  </ViewProvider>
                </div>
              </div>
            </main>
          );
          /* The landmark is the pane's CHILD, never inside a wrapper of its own — see
             PaneShell. */
          return pane
            ? <PaneShell label={pane.label} list={pane.list} layout={layout}>{main}</PaneShell>
            : main;
        })()}
        {/* FIXED TO THE BOTTOM ON A PHONE, the prototype's: the page's rows pass behind its blur. Nothing is hidden by it: the scroller above ends in the bar's height and the
            safe-area inset as padding (`--tabbar-h`) and scrolls a focused control clear of it (`scroll-pb`), so the last row of any page and the composer stand above the bar. */}
        <TabBar views={VIEWS} spaces={spaces} />
      </div>
    </div>
    {/* The toast for a decision still held (Undo), fixed above everything: the shell's, so it outlives the card and the route that made it. */}
    <UndoToast />
    <SaidToast />
    <PresenceAsk />
    </>
  );
}

function NotFound({ path }: { path: string }) {
  return (
    /* The testid is the contract, not the words: a check that decides a link is broken by
       searching the page text for "no such view" fails a correct product the moment the
       MANUAL gains a page explaining that message. A state must be detectable by something
       only that state has. */
    <div className="card mt-6 px-6 py-12 text-center" data-testid="no-such-view">
      <h1 className="m-0 text-lead font-semibold text-fg">That page doesn&apos;t exist.</h1>
      <p className="mx-auto mb-0 mt-2 max-w-[56ch] text-body text-fg-dim [overflow-wrap:anywhere]">
        Nothing is here at <span className="text-fg">{path}</span>.
      </p>
      {/* Terminal states get a way out. It points at a page by name rather than at `/`, so it keeps saying where it goes even when `/` is a redirect. */}
      <p className="mb-0 mt-4"><Link to="/today" className="text-ui font-semibold text-brand no-underline hover:underline">Go to Today</Link></p>
    </div>
  );
}
