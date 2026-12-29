/* THE OWNER'S DETAILS TAP OUTLIVES THE ROW THAT TOOK IT. A turn is drawn from the live run while it runs and from the stored message once the thread
 * reads it back, and those are two rows of the thread, so its Timeline is mounted again in between: a Details opened in that second was closed by the
 * new mount, the button said expanded a moment and then nothing was under the answer (e2e/answer-bar.spec.ts TH1). Kept per trace, for this tab.
 * A module of its own with no imports, so the unit tests' setup can clear it without loading the chat. */
const tapped = new Map<string, boolean>();

export const keptTap = (trace: string | null | undefined): boolean | undefined => (trace ? tapped.get(trace) : undefined);
export const keepTap = (trace: string | null | undefined, open: boolean): void => { if (trace) tapped.set(trace, open); };
/** Forget every tap: each unit test starts a fresh tab (`tests/setup.ts`). */
export const forgetDetailsTaps = (): void => tapped.clear();
