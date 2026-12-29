/* The one setting every test in this folder shares, wired in by `setupFiles` in
 * `vitest.config.ts` (it lives in `tests/` for the reason that file's header gives).
 *
 * testing-library's `findBy*` and `waitFor` give up after 1000 ms unless told otherwise. A role query
 * walks the whole accessibility tree of a jsdom document, and on a loaded runner one query, or a first
 * lazy load, can use up most of that second on its own. A deadline that is a guess about the runner is
 * fixed here, once, and not by retrying. Five seconds is long enough to ride out a busy runner and short
 * enough that a query which will never match still fails well inside vitest's `testTimeout`.
 *
 * `tests/async-timeout.test.ts` holds the number, so this file cannot be dropped from the
 * config, or emptied, without a test going red.
 */
import { act, configure, getConfig } from "@testing-library/react";
// React's own scheduler, the instance react-dom queues its work in (a dependency of react-dom, resolved from the same node_modules).
import { unstable_IdlePriority as idle, unstable_scheduleCallback as schedule } from "scheduler";

import { afterEach } from "vitest";

import { setHoldMs } from "../src/kernel/lib/decidehold";
import { forgetDetailsTaps } from "../src/surfaces/chat/detailsTaps";

/* A `findBy*` or `waitFor` that resolves has seen the DOM, and not yet the effects of the commit that drew it. React 19 runs a commit's passive effects in a
 * task of its own, and testing-library lets one 0 ms timer go by before it hands back: under load that timer can win (40 commits of 300 on a quiet machine
 * lagged it, `tests/effects-settled.test.tsx`). A page that registers a listener, starts a timer or settles a state in an effect was then pressed, or read, a
 * moment before it was ready: `approvals-page` lost the A it pressed on a card it had just drawn, and nothing else was wrong. So every wait ends by letting the
 * effects of what it saw run, and no test hands a half-started page to the next line.
 *
 * An empty `act` was the first try, and it was not enough: `act` flushes only work queued while it is open, and a commit made outside it (a mocked `api`
 * promise) queues its effects in React's scheduler, a task away. A state such an effect sets queues one more render, a task further. Under load the empty
 * `act` handed back between the two ("drawn 92" where "drawn 92 and ready" was due). So the wait now queues a task of idle priority in the same scheduler:
 * the scheduler runs every task of a higher priority first, the ones queued while it waits included, so when the idle one runs React has nothing left to
 * render or to flush. The `act` after it flushes what an `act`-scoped update queued, as before. */
const reactIsIdle = (): Promise<void> => new Promise((resolve) => { schedule(idle, () => { resolve(); }); });
const waited = getConfig().asyncWrapper;
configure({
  asyncUtilTimeout: 5000,
  asyncWrapper: async (callback) => {
    const found = await waited(callback);
    await reactIsIdle();
    await act(async () => {});
    return found;
  },
});

/* A decide is held four seconds for Undo (`decidehold.ts`). The tests that drive a card to its POST are about the POST, so they run with no
 * hold; `tests/decide-hold.test.tsx` puts the four seconds back and tests the hold itself. */
setHoldMs(0);

/* The Details taps a Timeline keeps per trace for the tab (`surfaces/chat/detailsTaps.ts`): every test is a fresh tab, and the fixtures reuse trace ids. */
afterEach(() => forgetDetailsTaps());
