/* THE MARK'S STORE: one model for the whole tab (`markstate.ts`), fed by whoever sees something (`applyFrame` for every frame, the tray for its rows, the shell for the cards
 * and the link) and read by every place the mark is drawn. It holds the clock too: the one timeout `view().until` asks for is set here, so a state ends on its own.
 *
 * A MODULE AND NOT A PROVIDER, as `runsended.ts` is: a frame is read below React (`applyFrame` is a pure function over a sink), and the first frame of a page can come
 * before the tray's chunk has loaded. Nothing here touches the DOM or React; `useMark.ts` is the hook.
 */
import { fresh, reduce, view, type MarkEvent, type MarkView } from "./markstate";

let model = fresh();
let shown: MarkView = view(model, 0);
let timer: ReturnType<typeof setTimeout> | undefined;
const watchers = new Set<() => void>();

const same = (a: MarkView, b: MarkView): boolean =>
  a.state === b.state && a.by === b.by && a.more === b.more && a.text === b.text && a.tool === b.tool && a.doing === b.doing && a.until === b.until;

/** THE RUN EACH STREAM NAMED LAST. A frame that names no run (`routed`, `delta`, `waiting`) belongs to the run its own stream last named, never to whatever another chat's stream named
 *  last: with two chats going, one's refusal must not stop the other's mark. A stream is whatever object its frames are applied through, and it goes with it. */
const named = new WeakMap<object, string>();

function inStream(event: MarkEvent, stream: object | undefined): MarkEvent {
  if (event.on !== "frame" || !stream) return event;
  const own = (event.payload as { trace_id?: string } | null)?.trace_id;
  if (own) named.set(stream, own);
  return { ...event, trace: own || named.get(stream) };
}

/** Something happened: the model takes it, the clock is set for what ends next, and a watcher is told if what is drawn changed. A frame says which stream it came in on. */
export function feed(event: MarkEvent, stream?: object): void {
  const now = Date.now();
  model = reduce(model, inStream(event, stream), now);
  const next = view(model, now);
  clearTimeout(timer);
  timer = next.until ? setTimeout(() => feed({ on: "tick" }), Math.max(0, next.until - now)) : undefined;
  if (same(next, shown)) return;
  shown = next;
  for (const fn of [...watchers]) fn();
}

/** What the mark draws now. The same object until it changes, which `useSyncExternalStore` needs. */
export const current = (): MarkView => shown;

export function onMark(fn: () => void): () => void {
  watchers.add(fn);
  return () => { watchers.delete(fn); };
}

/** A tab starts at rest. For tests, which share one module. */
export function resetMark(): void {
  clearTimeout(timer);
  timer = undefined;
  model = fresh();
  shown = view(model, 0);
  for (const fn of [...watchers]) fn();
}
