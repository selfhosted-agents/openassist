/* Chat — the thread, the steps and the provenance line under each answer, the approval card inline, and
 * a composer with the model pick and Stop.
 *
 * WHAT REMAINS HERE IS THE ARRANGEMENT, NOT THE MACHINERY. How a turn streams, stops and
 * pauses lives in `kernel/lib/useChatTurn.ts` and `TurnStore`; this is the prototype's chat page: the
 * head (the conversation's name and what answered), a 760px thread and the composer under it, beside the
 * routing that makes a conversation (and a single turn) a URL.
 *
 * The Chats pane is the shell's (the view declares `pane`), so the real sessions are drawn beside this page;
 * under 1024px the pane has closed, and `/chat` with nothing open draws the same list as the page (an `aside` named Chats, as the pane
 * is). At a desk `/chat` with nothing open is a fresh chat (`openNew.ts`). `/chat/new` (New chat) is a conversation not
 * yet made, drawn as the conversation at every width: the first message sent there makes it (`startSession`) and opens it at its own address.
 * The model pick is the pill in the composer's box; Stop and Send are one control that changes shape.
 */
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Navigate, Route, Routes, useLocation, useNavigate, useParams } from "react-router-dom";

import { ServiceBanner } from "../../kernel/ui/ServiceBanner";
import { Composer, type RunState } from "./Composer";
import { addImages } from "./Attach";
import { ModeToast } from "./ModeToast";
import { ChatModeContext, DEFAULT_MODE, MODE_TOAST, modeOf } from "./modes";
import { compactReasonWords, compactRequest } from "./compact";
import {
  AUTO_MODEL, ModelPick, type Listed,
} from "./ModelPick";
import { SessionRail } from "./SessionRail";
import { headTime, NEW_CHAT_ID } from "./SessionRow";
import { ChatHead } from "./ChatHead";
import { PickAnotherModel } from "./pickAnother";
import { SayWithUndoContext, useUndoAfterTurn } from "./sayWithUndo";
import { mergeThread } from "./merge";
import { ApprovalSheet } from "./ApprovalSheet";
import { Asked } from "./Turn";
import { FOLLOWUP } from "./ContinueLine";
import { BrowserDock as BrowserInlineDock, KeptRooms } from "./BrowserDock";
import { BrowserSessionProvider } from "../../kernel/lib/browserSession";
import { useChatTurn } from "../../kernel/lib/useChatTurn";
import { useEscapeStops } from "./useEscapeStops";
import { MemorySavedProvider } from "./MemorySaved";
import { useSeededDraft } from "./useSeededDraft";
import { useOpensNewChat, useWide } from "./openNew";
import { EMPTY_THREAD, type SessionDetail } from "../../kernel/lib/turntypes";
import type { ChainHealth } from "./Composer";
import { api, ApiError } from "../../kernel/lib/api";
import { errorText } from "../../kernel/ui/feedback";
import type { CompactResult, DecideResult, PermissionMode } from "../../contract/wire";
import type { Verb } from "../../kernel/shell/decisionRecords";
import { storeNewChat } from "./lazyChat";
import { NewChatSpace, useNewChatSpace } from "./NewChatSpace";
import { PluginsHere } from "./PluginsHere";
import { PrivateChip } from "./PrivateChip";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { useCommandSource } from "../../kernel/shell/commands";
import { useSpaces } from "../../kernel/lib/spaces";
import { Button, Mono } from "../../kernel/ui/kit";
import { useNarrow } from "../../kernel/lib/useNarrow";
import { Empty, Loaded } from "../../kernel/ui/State";
import { Toast } from "../../kernel/ui/Toast";
import { ConversationTraceRoute } from "./ConversationTraceRoute";
import { WatchRoute } from "./WatchRoute";
import { StillPausedTraces, useStillPaused } from "./stillPaused";
import { modelBackAt } from "./countdown";
import { useReportNotices } from "./notify";
import { useMarkSeen } from "../../kernel/lib/backgroundResults";
import { chatName, rememberTitles, useKnownName } from "../../kernel/lib/chatName";

/* Lazy: the transcript and the one-turn page are reached by a click, not by first paint. A New chat fetches the transcript's chunk as it
   opens, so its first message is never drawn behind "loading the transcript…". */
const loadThread = () => import("./Thread");
const STARTERS = ["What can you do here?", "Read a web page and sum it up", "Help me plan my week"];
const Transcript = lazy(() => loadThread().then((m) => ({ default: m.Thread })));
const RunOpened = lazy(() => import("./RunOpened").then((m) => ({ default: m.RunOpened })));
/* The replay harness is dev-only: the import is declared only under `import.meta.env.DEV`,
   so a production build emits no chunk for it at all. `ChatSurface` mounts it only when
   `?replay=` is also set. */
const ReplayHost = import.meta.env.DEV
  ? lazy(() => import("../../dev/replay/ReplayHost").then((m) => ({ default: m.ReplayHost })))
  : null;

/** Focus the first of these that is drawn: the pane's list and the page's own are both in the document, and
 *  one of them is `display: none` or `inert` at any width. Without layout (a test) the first that is not inert. */
function focusShown(found: NodeListOf<HTMLElement>): void {
  const all = [...found].filter((el) => !el.closest("[inert]"));
  (all.find((el) => el.getClientRects().length > 0) ?? all[0])?.focus({ preventScroll: true });
}

function ChatSurface() {
  const routed = useParams<{ sessionId: string }>().sessionId;
  /* `/chat/new` NAMES NO CONVERSATION: everything below reads it as one not yet made, as `/chat` is, but it draws the conversation and never the list. */
  const blank = routed === NEW_CHAT_ID;
  const sessionId = blank ? undefined : routed;
  const navigate = useNavigate();
  /* THE REPLAY HARNESS (dev only). `?replay=<scenario>` swaps the conversation column
     for the harness host, which stages canned frames through the real turn pipeline.
     Production never sees it: `DEV` is false in prod builds, and the lazy chunk below
     is only fetched when this is set. */
  const { search, key: entry } = useLocation();
  const replayName = import.meta.env.DEV
    ? new URLSearchParams(search).get("replay")
    : null;
  const [draft, setDraft] = useState("");
  const [focusToken, setFocusToken] = useState(0);
  /* Today's ask box opens this chat with words to send. They are held in `carried` and released below, once the
     mode lever has been read and applied: a turn sent on the first render would go out under the initial default. */
  const [carried, setCarried] = useState<string | null>(null);
  /* `openassist-auto` is the chain the Models page names, in order: the member that answers is
     recorded on the run and shown under the answer, so nothing is picked silently.
     THE PICK IS THE CONVERSATION'S: `PATCH /sessions/{id}` pins it on the server, which is what a
     turn that names no model of its own runs on, and a pick the server did not take goes back and
     is said. Until the conversation exists the pick is held here, and `startSession` pins it; the one this
     component just made keeps its pick on the way to its own address, and any other conversation starts on
     Auto until the server's value arrives (below). */
  const [model, setModel] = useState(AUTO_MODEL);
  const madeHere = useRef<string | null>(null);
  useEffect(() => { if (madeHere.current !== sessionId) setModel(AUTO_MODEL); }, [sessionId]);
  /* AFTER the reset above: its effect runs after it, so the model Today's box carried is the one this conversation starts on. */
  useSeededDraft(setDraft, setCarried, setModel);
  const [notice, setNotice] = useState<string | null>(null);
  const pickModel = useCallback((next: string) => {
    const before = model;
    setNotice(null);
    setModel(next);
    if (!sessionId) return;
    api(`/sessions/${encodeURIComponent(sessionId)}`, { method: "PATCH", body: { model: next } })
      .catch((error: unknown) => {
        setModel(before);
        setNotice(`not saved: ${errorText(error)}`);
      });
  }, [model, sessionId]);
  const [pinned, setPinned] = useState(true);
  /* THE MODE this conversation's next turn is sent under (`core/loop/mode.py`): the server's
     for a conversation that has one (below), the lever's for one not yet made, the owner's
     pick in between. Sent with every turn and on the new session, so the server never has to
     guess which the owner meant. */
  const [mode, setMode] = useState<PermissionMode>(DEFAULT_MODE);
  /* The owner's mode pick on its way to the server (`chooseMode`), which a send waits for. */
  const modeSaving = useRef<Promise<void> | null>(null);
  const { turns, busy, stopping, send, stop, rejectPlan, watch, resume, settleBusy, withdraw } =
    useChatTurn(model, sessionId, mode);
  /* STOP BRINGS THE OWNER BACK TO THE BOTTOM: what a stop leaves there (the partial answer and its note) is the thing they pressed it to read, wherever they had scrolled to. */
  const stopHere = useCallback(() => { setPinned(true); stop(); }, [stop]);
  const [starting, setStarting] = useState(false);
  /* THE FIRST MESSAGE OF A NEW CHAT is drawn at once while the conversation is made, and the thread this tab made is not read behind a skeleton. */
  const [firstSent, setFirstSent] = useState<string | null>(null);
  useEffect(() => { if (blank) void loadThread(); }, [blank]);
  /* A NEW CHAT AT A DESK HAS THE CARET IN ITS BOX (m1); a phone's keyboard stays down until the owner taps it. */
  const wide = useWide();
  /* A PHONE HAS NO ENTER TO SPEAK OF (p1), and a blank chat offers a few first questions that fill the box, never send. */
  const askHint = useNarrow() ? "Ask below." : "Ask below — Enter sends.";
  useEffect(() => { if (blank && wide) setFocusToken((n) => n + 1); }, [blank, wide]);
  /* AT A DESK `/chat` WITH NOTHING OPEN IS A FRESH CHAT (`openNew.ts`), as other chat apps open; the pane beside it lists the others. */
  const opening = useOpensNewChat(blank ? NEW_CHAT_ID : sessionId);
  /* FOCUS FOLLOWS A MOVE BETWEEN THE LIST AND A CONVERSATION. The row, the pen and the head's arrow each remove or hide the
     element that has focus, so without this focus falls to the page on every step, and the composer is behind every
     row of the list. Opening a conversation (not one this tab just made by sending its first message, where the caret is
     in the box and stays) focuses the conversation's title once its thread has loaded, so it is heard and the keyboard is
     at the thread; going back focuses the list's title. The heading and not the box, so a phone's keyboard stays down. */
  const conversation = useRef<HTMLElement>(null);
  const stoodAt = useRef(routed);
  const owes = useRef<"thread" | "list" | null>(null);
  useEffect(() => {
    if (stoodAt.current === routed) return;
    stoodAt.current = routed;
    /* `madeHere` names the last conversation this tab made by sending, and is only that one's until the owner leaves it:
       left set, going back to it from the list would read as "made here" and take no focus. */
    const mine = madeHere.current === sessionId;
    if (!mine) madeHere.current = null;
    /* A blank New chat takes no focus: the caret, if it was in the box, stays there with the words. */
    owes.current = blank ? null : !sessionId ? "list" : mine ? null : "thread";
  }, [routed, sessionId, blank]);
  const here = sessionId ?? "";
  const mine = turns.filter((turn) => turn.session === here);
  /* WHAT THE OWNER HAS SENT THE RUN THAT IT HAS NOT READ: while there is one, the round control is Interrupt, and what Esc does is the same press. A run whose stream dropped
     is not answering, and a message is not sent to it (nothing would read it): it stays in the box and the foot says why. */
  const pending = mine.filter((turn) => turn.state === "running").reduce(
    (n, turn) => n + (turn.steers ?? []).filter((s) => s.state === "sending" || s.state === "sent").length, 0);
  const stalled = mine.some((turn) => turn.state === "reconnecting");
  const [heldBack, setHeldBack] = useState(false);
  /* A Stop that landed before the server took the message: its words are back in the box, and the foot says so (m7). */
  const [stoppedEarly, setStoppedEarly] = useState(false);
  /* The cards the sheet has open (null before it has read them): a card tapped away stops the "waiting" words at the tap (m16). */
  const [sheetOpen, setSheetOpen] = useState<number | null>(null);
  const inFlight = starting || mine.some(
    (turn) => turn.state === "running" || turn.state === "reconnecting");
  useEffect(() => { if (!inFlight) setHeldBack(false); }, [inFlight]);
  /* THE FIRST MESSAGE'S BUBBLE AND "STOPPED BEFORE IT STARTED" ARE THIS ADDRESS'S: `/chat/new` and `/chat/:id` share this component, so both go when the address
     moves (the made chat draws its own question from then on), or New chat pressed mid-turn drew the last chat's question. */
  useEffect(() => { setFirstSent(null); setStoppedEarly(false); }, [routed]);
  const runGoing = useRef(false);
  runGoing.current = mine.some((turn) => turn.state === "running" || turn.state === "reconnecting");

  /* THE PICK IS AUTO AND THE MODELS A PROVIDER LISTS, and nothing else: offering the router's
     whole catalog here let the owner pick names no endpoint would answer. The chain is re-read
     when a run lands, because a run is what moves a member's health. */
  const runsRevision = useRevision("runs");
  /* READ AGAIN WHEN A RUN LANDS: a run is what moves a model's health, and the picker says which models did not answer. */
  const catalog = useResource<{ data?: Listed[] }>(() => api<{ data?: Listed[] }>("/models"), [runsRevision]);
  const chain = useResource<ChainHealth>(() => api<ChainHealth>("/models/chain"), [runsRevision]);
  const members = useMemo(() => chain.data?.chain || [], [chain.data]);
  /* THE IMAGES GOING WITH THE NEXT MESSAGE, and why they cannot go as they are: a model whose row says it takes none is named before the send (invariant 6: the owner
     picks another, nothing switches for them). Auto is the member a turn asks first. The server refuses the same case if this side does not know. */
  const [images, setImages] = useState<string[]>([]);
  const [imageNote, setImageNote] = useState<string | null>(null);
  const takeImages = useCallback((files: File[]) => {
    void addImages(images, files).then((added) => { setImages(added.images); setImageNote(added.refused); });
  }, [images]);
  const head = model === AUTO_MODEL ? chain.data?.asked_first ?? undefined : model;
  const headRow = catalog.data?.data?.find((row) => row.id === head);
  const headTakesNone = headRow?.images === false ? `${headRow.label || head} does not take images. Pick a model that does, or remove the image.` : null;
  const noImagesHere = images.length > 0 ? headTakesNone : null;
  useCommandSource(() => members.map((member) => ({
    id: `chat:model:${member.model}`,
    title: `Answer with ${member.model}`,
    group: "this conversation",
    keywords: `${member.model} model chain`,
    inert: () => (member.model === model ? "This conversation already answers with this one."
      : member.available ? null : `${member.model} is ${member.reason || "unavailable"} right now.`),
    run: () => pickModel(member.model),
  })), [members, model, pickModel]);

  /* Refetch the stored thread when the sessions revision moves — but not while a turn is
     streaming here: the live turn already draws what the refetch would, and swapping it for
     the stored rows mid-stream is a wipe-and-rebuild of the thing being read. */
  const sessionsRevision = useRevision("sessions");
  const [readAt, setReadAt] = useState("");
  useEffect(() => {
    if (!inFlight) setReadAt(sessionsRevision);
  }, [inFlight, sessionsRevision]);
  const spaces = useSpaces();
  const thread = useResource<SessionDetail>(
    () => (sessionId
      ? api<SessionDetail>(`/sessions/${encodeURIComponent(sessionId)}`)
      : Promise.resolve(EMPTY_THREAD)),
    [sessionId, readAt]);

  /* THE THREAD ON SCREEN IS THE ADDRESS'S, never the last one read: `useResource` keeps its last answer while the next read is on its way, so Back during a run
     drew the conversation just left (its title and its question) under the address of the one gone back to. A read that names another
     conversation is no thread here until this one's arrives. A new chat names none: the conversation just left is not its thread either, or its live run is
     adopted onto the chat not yet made and holds the box. */
  const detail = thread.data && (sessionId ? !thread.data.id || thread.data.id === sessionId : !thread.data.id) ? thread.data : null;
  /* AN EXISTING CONVERSATION IS NEVER "New chat" WHILE IT IS READ: its head says the name this page last read for it (the Chats list's or its own earlier read), or nothing yet
     (coming back to a running chat under load drew "New chat" over its skeleton for seconds). */
  const knownName = useKnownName(sessionId);
  useEffect(() => { if (detail?.id) rememberTitles([detail]); }, [detail]);

  /* What the server holds is the pick: a conversation opened after a reload, or in another tab,
     shows the model it is pinned to. Read only once the thread is this conversation's own. */
  const held = detail?.id === sessionId ? detail?.model : undefined;
  useEffect(() => { if (sessionId && held !== undefined) setModel(held || AUTO_MODEL); }, [sessionId, held]);

  /* THE MODE SHOWN: a stored conversation's own, and a New chat's the owner's default (the `chat.mode` lever) until the owner picks one.
     A pick in a New chat is the page's until its first message stores it (`storeNewChat` carries it): a late answer from `/settings` must
     not overwrite it, so the pick is remembered for this address (`entry`, the history entry) and the lever is not applied over it. The lever
     is read whichever conversation is open, so a New chat opened from another one shows the default at once, not that chat's mode. A reload
     is a new page: the pick is gone, and the control shows the default it falls back to. */
  const [pickedOn, setPickedOn] = useState<string | null>(null);
  const levers = useResource<{ settings?: { key: string; value?: unknown }[] }>(() => api("/settings"), [sessionId]);
  const served_mode = sessionId && detail?.id === sessionId ? detail.mode : undefined;
  const lever_mode = levers.data?.settings?.find((s) => s.key === "chat.mode")?.value;
  const knownMode = modeOf(sessionId ? served_mode : pickedOn === entry ? undefined : lever_mode) ?? undefined;
  useEffect(() => {
    if (!replayName && knownMode) setMode(knownMode);
  }, [knownMode, replayName, entry]);
  const [toast, setToast] = useState<string | null>(null);
  const clearToast = useCallback(() => setToast(null), []);
  /* A card that changed a setting says so here and offers the way back (`sayWithUndo.ts`). */
  const [undoable, setUndoable] = useState<{ message: string; undo: () => void } | null>(null);
  const sayWithUndo = useCallback((message: string, undo: () => void) => setUndoable({ message, undo }), []);
  const undoAfterTurn = useUndoAfterTurn(busy);

  const opened = Boolean(sessionId) && (detail?.id === sessionId || thread.error !== null);
  useEffect(() => {
    if (owes.current === "list") {
      owes.current = null;
      focusShown(document.querySelectorAll<HTMLElement>("[data-chats-title]"));
    } else if (owes.current === "thread" && opened) {
      owes.current = null;
      /* The caret is in the box: the owner began typing before this conversation opened (while it loaded),
         and the heading would take the rest of the sentence and the Enter that ends it. */
      const caret = document.activeElement;
      if (caret instanceof HTMLTextAreaElement && conversation.current?.contains(caret)) return;
      conversation.current?.querySelector<HTMLElement>("header h1")?.focus({ preventScroll: true });
    }
  }, [sessionId, opened]);

  /* A HELPER THE ADDRESS NAMES (`?helper=`, the Chats pane's child row) that this thread draws no line for, because the answer that started it is on
     another branch or was never written, opens on its own run page: the tap is never a no-op. Asked once the thread is read and its helper lines have had
     time to load (`Helpers.tsx` marks each line with `data-helper`). */
  const wantedHelper = new URLSearchParams(search).get("helper");
  useEffect(() => {
    if (!wantedHelper || !opened) return undefined;
    const check = window.setTimeout(() => {
      const drawn = [...document.querySelectorAll<HTMLElement>("[data-helper]")].some((line) => line.dataset.helper === wantedHelper);
      if (!drawn) navigate(`/chat/run/${encodeURIComponent(wantedHelper)}`, { replace: true });
    }, HELPER_GRACE_MS);
    return () => window.clearTimeout(check);
  }, [wantedHelper, opened, navigate]);

  /* A run this tab did not start (another tab, or before a reload) is adopted and streamed,
     so its Steps grow here too. A paused one is not: its card is the stored row's. */
  const liveRun = detail?.live;
  useEffect(() => {
    if (!liveRun?.trace_id || liveRun.state === "paused") return;
    const asked = [...(detail?.messages || [])].reverse().find((m) => m.role === "user");
    /* A PARENT'S FOLLOW-UP TURN (`core/subagents/followup.py`) answers the system's line, not the owner: it is adopted with no question to draw. */
    watch(liveRun.trace_id, asked?.kind === FOLLOWUP ? "" : asked?.content || "");
  }, [liveRun, detail?.messages, watch]);

  /* A RUN THIS TAB COULD NOT REJOIN MAY HAVE ENDED MEANWHILE, and nothing else would read the thread again: the revision the refetch above waits on may not have moved
     since the last read. Once per failed turn that names a run, so a turn that failed ordinarily costs one extra read, and a run that is still going is adopted again
     by the effect above (`watch`). */
  const { reload: readThreadAgain } = thread;
  const gaveUp = useRef<Set<number>>(new Set());
  useEffect(() => {
    for (const turn of turns) {
      if (turn.session !== here || turn.state !== "failed" || !turn.traceId || gaveUp.current.has(turn.key)) continue;
      gaveUp.current.add(turn.key);
      readThreadAgain();
    }
  }, [turns, here, readThreadAgain]);

  /* A background task's report or card landing while this tab is hidden is said out loud,
     if the owner said yes to that (`notify.ts`). */
  useReportNotices(detail);
  /* A BACKGROUND RESULT IN THIS CHAT IS SEEN while the chat is on screen: Today and the chat's row stop calling it new (`kernel/lib/backgroundResults.ts`). */
  useMarkSeen(detail?.id === sessionId ? sessionId : undefined, detail);

  const served = detail?.messages || [];
  const { shown, messages, staleParked, stored } = mergeThread(mine, served, sessionId, detail?.live);

  /* A PAUSE DECIDED SOMEWHERE THIS TAB NEVER WATCHED — another tab, the CLI, a reload
     elsewhere while this one sat open. `mergeThread` drops the stale local `paused` turn
     from `shown` the moment the served row for its trace is no longer parked, but the drop
     is a render decision only: nothing here ever ran the `resume()` that would ordinarily
     clear busy and drain the queue, so the composer stayed stuck asking for a decision that
     had already been made. Settled here, once per turn — the ref stops a turn that stays
     `staleParked` across renders (nothing about it changes once it is settled) from calling
     `settleBusy` again on every one of them. */
  const settledStale = useRef<Set<number>>(new Set());
  useEffect(() => {
    for (const turn of staleParked) {
      if (settledStale.current.has(turn.key)) continue;
      settledStale.current.add(turn.key);
      settleBusy(turn.session);
    }
  }, [staleParked, settleBusy]);

  // What `/compact` found — never a chat message, since a chat with no real middle to
  // summarise writes no row at all. Cleared the moment anything else happens in this
  // conversation, so it never outlives the exchange it was about.
  const [compactNote, setCompactNote] = useState<string | null>(null);
  const startFailed = useRef<string | null>(null);
  /* A NEW CHAT STARTED FROM A SPACE carries it in its address (`?space=`), shows it as a chip, and is filed under it when its first message stores it. */
  const newIn = useNewChatSpace(blank, search, spaces.rows);
  async function startSession(): Promise<string | null> {
    try {
      // One call: the mode, the pick and the space ride in with the row, so a refusal leaves no empty conversation behind.
      const made = await storeNewChat({ mode, model: model === AUTO_MODEL ? null : model, space: newIn?.name ?? null });
      startFailed.current = null;
      setNotice(null);
      madeHere.current = made.id;
      navigate(`/chat/${made.id}`, { replace: true });
      return made.id;
    } catch (error) {
      const why = error instanceof Error ? error.message : String(error);
      startFailed.current = why;
      setNotice(`could not start a conversation — ${why}`);
      return null;
    }
  }

  const submit = (text: string,
                  opts: { replaces?: number; planApproved?: boolean; without?: string; clientMsgId?: string; images?: (string | number)[] } = {},
                  withImages: string[] = []) => {
    if (!text.trim()) return;
    if (withImages.length && (noImagesHere || busy)) {
      setImageNote(noImagesHere ?? "An image goes with a message of its own: send it when this run has finished.");
      return;
    }
    if (stalled && busy && opts.replaces === undefined && !opts.planApproved && !opts.without) {
      /* THE RUN IS NOT ANSWERING: nothing would read this, so it is not sent. It stays in the box. */
      setDraft((now) => (now.trim() && now !== text ? `${now}\n${text}` : text));
      setHeldBack(true);
      return;
    }
    setDraft("");
    setImages([]);
    setImageNote(null);
    setHeldBack(false);
    setStoppedEarly(false);
    startFailed.current = null;
    setNotice(null);
    setCompactNote(null);
    setPinned(true);
    setStarting(true);
    if (!sessionId) setFirstSent(text.trim());
    /* A MODE PICK STILL ON ITS WAY GOES FIRST: the server takes a turn's mode only as narrower than the chat's recorded one. */
    const go = () => send(text, sessionId, startSession, withImages.length ? { ...opts, images: withImages } : opts);
    void (modeSaving.current ? modeSaving.current.then(go) : go())
      // The words come back if the conversation could not be started, or the run had no turn here to take them: typing it twice is
      // the cost of a failure the reader did nothing to cause.
      .then((kept) => {
        /* THE WORDS COME BACK AFTER WHAT WAS TYPED SINCE, never in place of it: both are the owner's, and neither may be lost. */
        const refused = typeof kept === "object" && kept ? kept.refused : null;
        if (startFailed.current || kept === "kept" || kept === "unsent" || refused !== null) {
          setDraft((now) => (now.trim() && now !== text ? `${now}\n${text}` : text));
          if (withImages.length) setImages((now) => [...withImages, ...now]);
        }
        if (refused !== null) setImageNote(refused);
        if (kept === "kept" && runGoing.current) setHeldBack(true);          // a run that is going did not take it: the foot says why
        if (kept === "unsent") setStoppedEarly(true);
      })
      .finally(() => { setStarting(false); setFirstSent(null); });
  };

  /* THE WORDS FROM TODAY go out once, after the lever has answered and `mode` has taken its value, so the turn and the
     conversation it starts carry the owner's mode. A lever that could not be read leaves the mode unknown, and the
     words are then a draft in the box, never an Act turn the owner did not choose. */
  const released = useRef(false);
  const leverAnswered = levers.data !== null || levers.error !== null;
  const modeTaken = knownMode === undefined || mode === knownMode;
  useEffect(() => {
    if (carried === null || !leverAnswered || !modeTaken || released.current) return;
    released.current = true;
    setCarried(null);
    if (levers.error) setDraft(carried);
    else submit(carried);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [carried, leverAnswered, modeTaken]);

  /* `/compact`, alone or with the words to keep (`/compact keep the invoice numbers`): the words ride the request as the focus of the one summary and are never sent as a
     message. Anything that merely starts with the word (`/compactness`) is an ordinary question and is sent as one; it stays out of ⌘K, since nothing that
     spends belongs there, and a composer command is the one door it needs. */
  const runCompact = (instructions: string) => {
    if (!sessionId) { setNotice("/compact needs an open conversation — send a message first"); return; }
    setDraft("");
    setNotice(null);
    setCompactNote(null);
    void api<CompactResult>(`/sessions/${encodeURIComponent(sessionId)}/compact`, { method: "POST", ...(instructions ? { body: { instructions } } : {}) })
      .then((result) => {
        if (result.compacted) {
          // The route wrote a new row; the stored thread is the truth of it now.
          setReadAt(`compact:${Date.now()}`);
        } else {
          setCompactNote(compactReasonWords(result.reason, result.folded));
        }
      })
      .catch((error: unknown) => {
        // 409 busy: a run of this conversation is still going or parked on a card, and
        // the server's own sentence already says what to do about it.
        setNotice(error instanceof ApiError ? error.message
          : `/compact did not run — ${error instanceof Error ? error.message : String(error)}`);
      });
  };

  const submitOrCompact = (text: string) => {
    const asked = compactRequest(text);
    if (asked) { runCompact(asked.instructions); return; }
    submit(text, {}, images);
  };

  const switchBranch = (messageId: number) => {
    if (!sessionId) return;
    setNotice(null);
    setCompactNote(null);
    void api(`/sessions/${encodeURIComponent(sessionId)}`,
             { method: "PATCH", body: { head_id: messageId } })
      .then(() => setReadAt(`branch:${messageId}`))
      .catch((error: unknown) =>
        setNotice(`the branch did not switch — ${error instanceof Error ? error.message : String(error)}`));
  };

  /* A CARD DECIDED, ANYWHERE IN THIS THREAD. `resume()` carries an approve to its
     second leg and a deny to the queue it was holding — see `useChatTurn.ts` for which is
     which. The refetch below is the other half of the same fix: `readAt`'s ordinary effect
     declines to run while ANYTHING in this conversation is in flight, which used to include
     the very turn whose card was just decided, and stalled the whole thread on it. Bumped
     with its own key rather than waiting on `sessionsRevision`, so a decision is never held
     hostage by an unrelated turn still streaming beside it. */
  const onApprovalDecided = (traceId: string, verb: Verb, answered?: Promise<DecideResult>) => {
    resume(traceId, verb !== "deny", answered);
    setReadAt(`decide:${Date.now()}`);
  };

  /* SWITCHING THE MODE says what it means, and keeps it: the toast is the page's, the PATCH is the one thing that widens a
     conversation's mode (a turn's own only narrows it), so a send waits for it and a refused one puts the mode back. */
  const chooseMode = (next: PermissionMode) => {
    const before = mode;
    setMode(next);
    setToast(MODE_TOAST[next]);
    if (!sessionId) { setPickedOn(entry); return; }
    const saving: Promise<void> = api(`/sessions/${encodeURIComponent(sessionId)}`, { method: "PATCH", body: { mode: next } })
      .then(() => undefined, (error: unknown) => {
        setMode(before);
        setNotice(`the mode was not kept — ${error instanceof Error ? error.message : String(error)}`);
      })
      .finally(() => { if (modeSaving.current === saving) modeSaving.current = null; });
    modeSaving.current = saving;
  };
  /* THE PLAN CARD'S TWO WAYS OUT besides approving it, through a context so the thread needs no
     prop for them: Change… puts the plan words in the box, Reject ends the held run. */
  const heldTrace = detail?.live?.state === "paused" ? detail.live.trace_id : undefined;
  const modeContext = useMemo(() => ({
    mode,
    onChangePlan: () => { setDraft("Change the plan: "); setFocusToken((n) => n + 1); },
    /* a revived held plan is not a local turn: name its own trace so the cancel reaches it */
    onRejectPlan: () => rejectPlan(heldTrace),
  }), [mode, rejectPlan, heldTrace]);

  /* A PAUSE THIS TAB HAS ANSWERED IS NOT WAITING: the stored run reads paused until its leg ends, a minute on a cold model, but the turn here is running again from the Deny
     (`resume`), so the header, the box's foot and the check below go with the card instead of staying until the closing words. */
  const storedLive = detail?.live;
  const live = storedLive?.state === "paused" && shown.some((t) => t.traceId === storedLive.trace_id && t.state === "running") ? undefined : storedLive;
  /* A PAUSED RUN WHOSE CARD THE OWNER DENIED (the process that runs turns could not be reached) is still paused, and not waiting for a yes: said so where the thread says it waits. */
  const denied = useStillPaused(live?.state === "paused", sessionId);
  const stuck = live?.state === "paused" && live.why === "needs_approval" && denied.size > 0;
  /** Something has been said here: the box is a reply, and there is a trace to open. */
  const started = messages.length > 0 || shown.length > 0;
  /* THE CONVERSATION'S OWN PAGE, in ⌘K while it is open: its trace once there is something to trace (the header carries no link to it). */
  useCommandSource(() => (sessionId ? [
    ...(started ? [{ id: "chat:trace", title: "Trace: this conversation", group: "this conversation", keywords: "calls decisions waterfall",
                     hint: "every model call, tool call and decision", run: () => navigate(`/chat/${encodeURIComponent(sessionId)}/trace`) }] : []),
  ] : []), [sessionId, started, navigate]);
  /* A CARD IN THE THREAD CAN ASK FOR THE PICKER (a refusal's "Pick another model"), and there is no pill to hang it from: the sheet is the page's, and focus goes back to the card's button. */
  const [picking, setPicking] = useState(false);
  const askForPicker = useCallback(() => setPicking(true), []);
  const pick = (
    <ModelPick model={model} onModel={pickModel} models={catalog.data ? catalog.data.data ?? [] : null}
      modelsError={catalog.error} onRetry={catalog.reload}
      chain={chain.data} chainError={chain.error} autoMode={mode === "auto"} compact />
  );
  /* WHERE THE RUN STANDS, said above the box wherever the thread is scrolled: a card or plan waiting on the owner first, then a run going, then how the last one here ended. */
  const cardWaits = live?.state === "paused" && (live.why === "needs_spec" || (live.why === "needs_approval" && (stuck || sheetOpen !== 0)));
  /* A PAUSE NO CARD ASKS (a key gone, an answer, one this page has no words for): read from the stored run, so a reload says it, and the box's foot names it. */
  const pausedFor = live?.state === "paused" && live.why !== "needs_approval" && live.why !== "needs_spec"
    ? { why: live.why || "needs_you", trace: live.trace_id } : null;
  const lastHere = mine[mine.length - 1];
  const runState: RunState | null = cardWaits || pausedFor || mine.some((turn) => turn.state === "paused") ? "waiting"
    : inFlight ? (mine.some((turn) => turn.stop === "heard") ? "stopped" : "working")
    : lastHere?.state === "done" || lastHere?.state === "stopped" || lastHere?.state === "failed" ? lastHere.state
    : null;
  /* ESC TWICE STOPS A RUN THAT IS WORKING, and never one waiting on a card or a plan: that stop would withdraw the card (`useEscapeStops`). */
  const escArmed = useEscapeStops(busy, stopping, stopHere, runState === "waiting");
  /* THE APPROVAL SHEET RIDES WITH THE BOX (`sheet`), so what floats above the box floats above a card too. */
  const composer = (sheet: ReactNode = null) => (
    <Composer sheet={sheet}
      draft={draft} onDraft={setDraft} escArmed={escArmed}
      onSend={() => submitOrCompact(draft)} onStop={stopHere} busy={busy} stopping={stopping}
      pending={pending} notDelivered={heldBack} stoppedEarly={stoppedEarly} mode={mode} onMode={chooseMode} started={started}
      cardWaits={cardWaits} denied={stuck} pausedFor={pausedFor} runState={runState}
      focusToken={focusToken}
      pick={pick}
      images={images} onImages={takeImages} imageNote={noImagesHere ?? imageNote}
      onRemoveImage={(index) => { setImages((now) => now.filter((_, at) => at !== index)); setImageNote(null); }}
      scope={!sessionId || detail?.id === sessionId ? (
        <>
          <PluginsHere space={(sessionId ? detail?.space : newIn?.name) ?? null} />
          {sessionId ? <PrivateChip session={sessionId} onClean={thread.reload} /> : null}
          {sessionId ? <KeptRooms session={sessionId} busy={busy} /> : null}
        </>
      ) : null}
      pinned={pinned} onJumpToLatest={() => setPinned(true)} />
  );
  const transcript = (session: string) => (
    <Suspense fallback={<Mono dim>loading the transcript…</Mono>}>
      <MemorySavedProvider settled={mine.filter((turn) => turn.state !== "running" && turn.state !== "reconnecting").length}>
        <Transcript turns={shown} messages={messages} stored={stored}
          tree={detail?.tree} headId={detail?.head_id ?? null} cleanAfter={detail?.clean_after ?? null}
          onSend={submit} onSwitch={switchBranch} busy={busy} noImages={headTakesNone}
          onWithdraw={(messageId) => { void withdraw(session, messageId).then(() => setReadAt(`withdraw:${Date.now()}`)); }}
          pinned={pinned} onPinnedChange={setPinned} runState={escArmed ? null : runState}
          note={compactNote} modelBackAt={modelBackAt(chain.data)} session={session}
          onRetry={(text, clientMsgId) => submit(text, clientMsgId ? { clientMsgId } : {})} fill />
      </MemorySavedProvider>
    </Suspense>
  );

  return (
    <div className="flex-1 min-h-0 flex flex-col">
      {/* The browser session lives above the section so the dock (below the thread)
          and the replay harness (which stages sessions) share it. */}
      <BrowserSessionProvider>
      <ChatModeContext.Provider value={modeContext}>
      <PickAnotherModel.Provider value={askForPicker}>
      <SayWithUndoContext.Provider value={sayWithUndo}>
      <StillPausedTraces.Provider value={denied}>
      {notice ? <p className="text-meta text-stop mb-2 mt-0" role="alert">{notice}</p> : null}
      <ServiceBanner />
      {/* A PHONE'S `/chat` IS THE LIST, as the prototype draws it (`list-only`): the pane has closed, so the page
          holds the Chats and the conversation column waits behind a conversation. */}
      {sessionId || blank ? null : (
        <aside aria-label="Chats" className="flex-1 min-h-0 flex flex-col min-[1024px]:hidden"><SessionRail page /></aside>
      )}
      <section aria-label="conversation" ref={conversation}
        className={`flex-1 min-w-0 min-h-0 flex flex-col ${sessionId || blank ? "" : "max-[1023px]:hidden"}`}>
        <ChatHead title={sessionId && !detail ? knownName ?? "" : chatName(detail?.title)}
          time={sessionId ? headTime(detail?.updated_ms) ?? "" : null}
          thread={sessionId && detail?.id === sessionId ? {
            id: sessionId, title: detail?.title || "", pinned: Boolean(detail?.pinned_at),
            space: detail?.space ?? null, folder: detail?.folder_id ?? null,
            goal: detail?.goal ?? null,
            forkAt: [...(detail?.messages ?? [])].reverse().find((m) => m.role === "assistant" && m.status === "ok" && !m.kind)?.id ?? null,
          } : null}
          spaceTitle={spaces.rows?.find((row) => row.name === detail?.space)?.title ?? null}
          onChanged={thread.reload} />
        {replayName && ReplayHost ? (
          <>
            <Suspense fallback={<Mono dim>loading the replay harness…</Mono>}>
              <ReplayHost name={replayName} onMode={setMode} />
            </Suspense>
            {composer()}
          </>
        ) : (
        <div className="flex-1 min-h-0 flex">
          <div className="flex-1 min-w-0 flex flex-col min-h-0">
            {/* THE READING AREA TAKES THE ROOM IN EVERY STATE (loading, the lazy transcript, nothing said yet), so the box is at the bottom from the first paint:
                under a skeleton that took only its own height it stood under the head, then dropped to the bottom when the thread came (a layout shift). */}
            <div className="flex-1 min-h-0 flex flex-col">
            {/* A CHAT THIS TAB JUST MADE IS DRAWN FROM ITS LIVE TURNS WHILE A READ IS OUT, through the same Loaded as every other read: a branch of its own
                here was another element in this place, so each read the run's end starts put a new thread in place of the one on screen, and the reader's
                scroll, an open source and an open Details went with it. */}
            {sessionId ? (
              <Loaded resource={madeHere.current === sessionId && thread.loading && shown.length
                ? { ...thread, first: false, error: null, notFound: false, data: thread.data ?? EMPTY_THREAD } : thread}
                isEmpty={() => !messages.length && !shown.length}
                empty={{ title: "Nothing said yet.", hint: askHint }}
                missing={{ title: "This chat is gone.", hint: "It was deleted, or the link is not to a chat on this machine.",
                  action: <Button primary to="/chat/new">New chat</Button> }}>
                {() => transcript(sessionId)}
              </Loaded>
            ) : blank ? (
              <>
                {newIn ? <NewChatSpace title={newIn.title} /> : null}
                {firstSent ? <Asked>{firstSent}</Asked> : <Empty title="Nothing said yet." hint={askHint} action={(
                  <span className="flex flex-wrap justify-center gap-2">
                    {STARTERS.map((words) => <Button key={words} onClick={() => { setDraft(words); setFocusToken((n) => n + 1); }}>{words}</Button>)}
                  </span>)} />}
              </>
            ) : opening ? null : (
              <Empty title="Pick a conversation, or start one."
                hint="Everything you have asked lives here." />
            )}
            </div>
            {composer(sessionId ? (
              <ApprovalSheet messages={messages} turns={shown} session={sessionId}
                onApprovalDecided={onApprovalDecided} onOpen={setSheetOpen} />
            ) : null)}
          </div>
        </div>
        )}
      </section>
      <BrowserInlineDock />
      {/* The turn inspector portals here so its `fixed` overlay sits above the page
          chrome rather than inside the thread's scroll container. */}
      <div id="chat-inspector-root" />
      {toast ? <ModeToast message={toast} onGone={clearToast} /> : null}
      {undoable ? (
        <Toast message={undoable.message} onGone={() => setUndoable(null)} testId="undo-toast" lasts={8000}
          action={{ label: "Undo", run: () => { if (undoAfterTurn(undoable.undo)) setToast("They go back when this answer is done."); setUndoable(null); } }} />
      ) : null}
      <ModelPick sheetOnly open={picking} onOpenChange={setPicking} model={model} onModel={pickModel}
        models={catalog.data ? catalog.data.data ?? [] : null} chain={chain.data} chainError={chain.error} />
      </StillPausedTraces.Provider>
      </SayWithUndoContext.Provider>
      </PickAnotherModel.Provider>
      </ChatModeContext.Provider>
      </BrowserSessionProvider>
    </div>
  );
}

/** How long a thread's helper lines may take to load before a `?helper=` it draws no line for opens that helper's own run page instead. */
const HELPER_GRACE_MS = 2_500;

function RunRoute() {
  const { traceId = "" } = useParams<{ traceId: string }>();
  return (
    <Suspense fallback={<Mono dim>loading the turn…</Mono>}>
      <RunOpened traceId={traceId} />
    </Suspense>
  );
}

export default function Chat() {
  return (
    <Routes>
      <Route index element={<ChatSurface />} />
      {/* ONE TURN, opened from Activity when it belongs to no conversation — a job's run.
          A held row of a conversation opens the conversation, where its card can be tapped; every
          other conversation row opens its trace page, `:sessionId/trace` below. */}
      <Route path="run/:traceId" element={<RunRoute />} />
      <Route path=":sessionId/trace" element={<ConversationTraceRoute />} />
      <Route path=":sessionId/watch/:node?" element={<WatchRoute />} />
      <Route path=":sessionId" element={<ChatSurface />} />
      <Route path="*" element={<Navigate to="/chat" replace />} />
    </Routes>
  );
}
