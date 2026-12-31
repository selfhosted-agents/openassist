/* The first-run steps' small rules that are not drawing: which step to go on from when the app is opened again, what the chat chain becomes when a model is tested, and
 * which provider rows are finished on Models rather than here. `Welcome` holds the flow; these are its decisions, kept testable on their own. */

/** Where the step reached is kept in this browser: a per-viewer convenience, so a private window or blocked storage only means the steps start at the first one. */
const STEP_KEY = "openassist.welcome.step";

/** Keep the step reached (zero-based). */
export function keepStep(step: number): void {
  try { window.localStorage.setItem(STEP_KEY, String(step)); } catch { /* storage is a convenience: without it the steps start at the first */ }
}

/** The step reached on an earlier visit, or 0. */
export function keptStep(): number {
  try {
    const n = Number(window.localStorage.getItem(STEP_KEY));
    return Number.isInteger(n) && n > 0 ? n : 0;
  } catch {
    return 0;
  }
}

/** The chat models these steps set this visit, kept beside the step so a reload mid-step still replaces them (model ids only, never a key or an address). */
const HERE_KEY = "openassist.welcome.models";

export function keepHere(members: readonly string[]): void {
  try { window.localStorage.setItem(HERE_KEY, JSON.stringify(members)); } catch { /* without it a reload keeps an earlier pick as a fallback */ }
}

export function keptHere(): string[] {
  try {
    const got = JSON.parse(window.localStorage.getItem(HERE_KEY) ?? "[]") as unknown;
    return Array.isArray(got) ? got.filter((m): m is string => typeof m === "string") : [];
  } catch {
    return [];
  }
}

/** The steps are done: the next run of them (Settings › Run setup) starts at the first, with nothing set by an earlier visit. */
export function forgetStep(): void {
  try { window.localStorage.removeItem(STEP_KEY); window.localStorage.removeItem(HERE_KEY); } catch { /* nothing kept, nothing to forget */ }
}

/** AN ENDPOINT YOU RUN THAT IS NOT SET UP YET (its address waits on the owner): the step takes its address, its key and whether it costs nothing per call, and puts the
 *  card that approves the address in front of the owner, as the Models page does, so setup is finished here. Such a row is offered after the ones that already answer. */
export const unsetEndpoint = (p: { group: string; state: string }): boolean => p.group === "custom" && p.state !== "ready";

/** THE CHAIN A TESTED MODEL MAKES: it in place of the chain's first model, which is never kept behind it as a fallback (a model picked at setup and then
 *  replaced kept answering when the new one was slow, and the owner never chose it). The backups the owner added after the first model stay where they were;
 *  a model these steps set earlier this visit is never one of them. */
export function nextChain(member: string, chain: readonly string[], setHere: readonly string[], most: number | null): string[] {
  return [member, ...chain.slice(1).filter((m) => m !== member && !setHere.includes(m))].slice(0, most ?? undefined);
}

/** What `setHere` becomes once `member` answered: it is added only when the chain as first read this visit did not hold it, so re-testing a model the owner already
 *  had never marks it as the steps' own. */
export function setHereAfter(member: string, setHere: readonly string[], before: readonly string[]): string[] {
  return before.includes(member) || setHere.includes(member) ? [...setHere] : [...setHere, member];
}
