/* Telling the server that the browser broke: the one class of defect that can ONLY appear in
 * the client, and that a console nobody is reading does not report.
 *
 * BOUNDED, QUIET, AND NEVER LOAD-BEARING. This is a diagnostic, so it must not become a
 * second failure: it never throws, never retries, never blocks a render, and drops on the
 * floor rather than queueing if the server is unreachable — which it will be, since "the
 * server went away" is one of the things it exists to report.
 */
import { api } from "./api";

export type ClientError = {
  kind: "render" | "window" | "promise" | "stream";
  message: string;
  stack?: string;
  where?: string;
  componentStack?: string;
};

/** At most this many reports per page load.
 *
 *  A render loop can throw thousands of times a second, and a beacon without a ceiling would
 *  turn a broken screen into a denial of service against the instance it is trying to tell.
 *  Ten is enough to see the shape of a problem; the eleventh adds nothing a human will read. */
const MAX_PER_PAGE = 10;

/** Identical messages are collapsed. The same error from the same place is one fact however
 *  many times it happens, and the count is not worth a second request. */
const seen = new Map<string, Promise<boolean>>();
let sent = 0;

/** The page is being left (a reload, a hard navigation, a closed tab): the browser ends the live stream's request itself, and that is a "network error" nobody
 *  was expecting only if nobody was watching the page go. A row for it said nothing about the server and buried the ones that do: 421 rows in one walk, none
 *  within eight seconds of a load. Set on the way out, cleared if the page comes back from the back-forward cache. */
let leaving = false;

/** The browser's own note that a resize observer's callback changed the layout it was watching, so it delivers the rest next frame. Nothing broke, and every
 *  engine raises it as a window "error"; one walk's phone run filed it as a defect. Only these two exact sentences are dropped. */
const RESIZE_LOOP = /^ResizeObserver loop (completed with undelivered notifications|limit exceeded)\.?$/;

/** Whether the report reached the server: the error screen says "already reported" only then. A repeat answers as the first did, and one over the ceiling was not sent. */
export function report(error: ClientError): Promise<boolean> {
  if (leaving && error.kind === "stream") return Promise.resolve(false);
  const fingerprint = `${error.kind}:${error.where || ""}:${error.message}`;
  const earlier = seen.get(fingerprint);
  if (earlier) return earlier;
  if (sent >= MAX_PER_PAGE) return Promise.resolve(false);
  sent += 1;

  // Fire and forget, and swallow deliberately. A failed report is not worth a console line:
  // the most likely reason it failed is the outage being reported, and a diagnostic that
  // complains about being unable to complain is noise on top of a real problem.
  const reached = api("/client-errors", {
    method: "POST",
    body: {
      kind: error.kind,
      message: String(error.message || "").slice(0, 2000),
      stack: String(error.stack || "").slice(0, 4000),
      where: String(error.where || "").slice(0, 200),
      component_stack: String(error.componentStack || "").slice(0, 4000),
      url: window.location.pathname + window.location.search,
      // No agent string: the server reads it off the request (`record_client_error`), and the page asks no device question (`tests/repo/test_one_code_path.py`).
    },
  }).then(() => true, () => false);
  seen.set(fingerprint, reached);
  return reached;
}

/** Catch what React cannot: errors outside the render tree.
 *
 *  An error boundary sees render, lifecycle and effect throws. It does not see an event
 *  listener that throws, a `setTimeout` callback, or a rejected promise nobody awaited — and
 *  those are most of what actually goes wrong in a streaming client. Installed once from
 *  `main.tsx`.
 */
export function installGlobalHandlers(): void {
  window.addEventListener("beforeunload", () => { leaving = true; });
  window.addEventListener("pagehide", () => { leaving = true; });
  window.addEventListener("pageshow", () => { leaving = false; });
  window.addEventListener("error", (event) => {
    if (RESIZE_LOOP.test(event.message || "")) return;
    report({
      kind: "window",
      message: event.message || String(event.error || "unknown error"),
      stack: event.error instanceof Error ? event.error.stack || "" : "",
      where: `${event.filename || "?"}:${event.lineno || 0}`,
    });
  });

  window.addEventListener("unhandledrejection", (event) => {
    const reason = event.reason;
    report({
      kind: "promise",
      message: reason instanceof Error ? reason.message : String(reason),
      stack: reason instanceof Error ? reason.stack || "" : "",
      where: "unhandled rejection",
    });
  });
}
