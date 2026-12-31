/* WHEN THE SERVER CANNOT BE REACHED, what a screen says and what it does not claim. Every chunk of the app (a page, the mark's panel, a sheet) is fetched from the server, so a
 * chunk that will not load while the server is down is the server's absence, not a fault in the browser: the screen says so in place of the part that did not open. The error screen
 * says only whether its report was saved: that proves nothing of what caused the fault, what stopped, or whether the server is up. */

/** The line the mark's now line and the panel both open with while the link is down. */
export const CANT_REACH = "Can't reach your OpenAssist";
/** In place of a part whose chunk could not be fetched. */
export const OPENS_WHEN_BACK = `${CANT_REACH}; this opens when it is back`;
/** The panel's own line while it cannot ask what is running (it cannot tell "nothing" from "no answer"). */
export const CANT_ASK = "Can't ask what is running right now.";
/** The error screen's one claim, whether its report was saved: no more is known. A saved report does not say the browser caused it or that nothing stopped; an unsaved one does not say the server is down. */
export const REPORT_SAVED = "A report of this was saved.";
export const REPORT_NOT_SAVED = "A report of this could not be saved.";
export const RELOAD = "Reload this page";

/** What each engine says when a dynamic import cannot be fetched: Chrome and Edge "Failed to fetch dynamically imported module", Firefox "error loading dynamically imported
 *  module", Safari "Importing a module script failed", and a bundler's own "Loading chunk 12 failed". */
const CHUNK_FAILED = /dynamically imported module|importing a module script failed|loading (css )?chunk \S+ failed|unable to preload css/i;

/** Whether this error is a chunk that could not be fetched, which is a link problem and not a render fault. */
export function isChunkLoadError(error: unknown): boolean {
  return error instanceof Error && (error.name === "ChunkLoadError" || CHUNK_FAILED.test(error.message));
}
