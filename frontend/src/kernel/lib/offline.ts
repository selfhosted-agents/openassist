/* WHEN THE SERVER CANNOT BE REACHED, what a screen says and what it does not claim. Every chunk of the app (a page, the mark's panel, a sheet) is fetched from the server, so a
 * chunk that will not load while the server is down is the server's absence, not a fault in the browser: the screen says so in place of the part that did not open, and the
 * error screen says "the browser, not the server" and "already reported" only when a report reached the server. */

/** The line the mark's now line and the panel both open with while the link is down. */
export const CANT_REACH = "Can't reach your OpenAssist";
/** In place of a part whose chunk could not be fetched. */
export const OPENS_WHEN_BACK = `${CANT_REACH}; this opens when it is back`;
/** The panel's own line while it cannot ask what is running (it cannot tell "nothing" from "no answer"). */
export const CANT_ASK = "Can't ask what is running right now.";
/** The error screen's two claims, each said only when it is true: a report that reached the server says the server is up and has the report; one that did not says so. */
export const BROWSER_NOT_SERVER = "Nothing was interrupted — this is the browser, not the server.";
export const NOT_REPORTED = "This could not be reported: your OpenAssist could not be reached.";
export const RELOAD = "Reload this page";

/** What each engine says when a dynamic import cannot be fetched: Chrome and Edge "Failed to fetch dynamically imported module", Firefox "error loading dynamically imported
 *  module", Safari "Importing a module script failed", and a bundler's own "Loading chunk 12 failed". */
const CHUNK_FAILED = /dynamically imported module|importing a module script failed|loading (css )?chunk \S+ failed|unable to preload css/i;

/** Whether this error is a chunk that could not be fetched, which is a link problem and not a render fault. */
export function isChunkLoadError(error: unknown): boolean {
  return error instanceof Error && (error.name === "ChunkLoadError" || CHUNK_FAILED.test(error.message));
}
