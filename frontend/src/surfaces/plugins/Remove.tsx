/* Remove on a plugin's page, last in its side column. The button opens the prototype's sheet, "Remove <name>?": what removing does now
 * (`GET /plugins/{name}/removal`) as two lists, Goes and Stays, each line printed whole in plain words; the tap on Remove inside it is the
 * only thing that writes (`DELETE /plugins/{name}`), and Cancel or Escape writes nothing. A removal blocked by a running call says why and
 * offers no Remove. What the answer says did not happen is told before the owner leaves, and the way on is Plugins, which says it was
 * removed. Withdrawing reach is never gated, so there is no card.
 */
import { lazy, Suspense, useRef, useState } from "react";

import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { Button, Card } from "../../kernel/ui/kit";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Failed, Skeleton } from "../../kernel/ui/State";
import { Lines } from "./Lines";
import type { Left, Removal, Removed } from "./types";

/* Lazy, for the rule `ui/Sheet.tsx` states: Radix rides the sheet's chunk and the page does not pay for it until Remove is pressed. */
const RemoveSheet = lazy(() => import("./RemoveSheet"));

type Who = { name: string; title: string };

/** What removing says, read when the sheet opens (a call that began since the last time is a reason the answer changed). */
export function useRemoval(name: string) {
  return useResource<Removal>(() => api<Removal>(`/plugins/${encodeURIComponent(name)}/removal`), [name]);
}

/** The sheet's body: Goes and Stays, or why it is blocked, or why it could not be read. */
export function RemovalBody({ removal }: { removal: ReturnType<typeof useRemoval> }) {
  const one = removal.error ? null : removal.data;
  return (
    <div className="px-4 pt-3">
      {removal.error ? <Failed error={removal.error} retry={removal.reload} read="what removing it does" />
        : !one ? <Skeleton lines={3} shape="row" />
          : one.blocked ? <p className="m-0 max-w-[62ch] border-l-2 border-line-hi pl-3 text-ui text-fg">{one.blocked.says}</p>
            : (
              <div className="grid grid-cols-1 gap-4 min-[34rem]:grid-cols-2">
                <Lines title="Goes" label="goes" lines={one.goes.map((line) => line.says)} />
                <Lines title="Stays" label="stays" lines={one.stays.map((line) => line.says)} />
              </div>
            )}
    </div>
  );
}

/** What is told after a removal whose cleanup did not all happen: each step and why, then the way on. */
export function RemovedCard({ title, left }: { title: string; left: Left[] }) {
  return (
    <Card title={`Removed ${title}`}>
      <div role="group" aria-label={`Removed ${title}`}>
        <p className="m-0 max-w-[62ch] text-ui text-fg">Removed. These steps did not happen:</p>
        <ul aria-label="left" className="m-0 mt-2 list-none p-0 text-ui text-fg">
          {left.map((one, i) => (
            <li key={`${one.step}:${i}`} className="mt-1 first:mt-0 [overflow-wrap:anywhere]">
              <b className="font-mono font-semibold">{one.step}</b>{": "}{one.says}
            </li>
          ))}
        </ul>
        <div className="mt-4"><Button to="/plugins">Go to Connectors</Button></div>
      </div>
    </Card>
  );
}

/** The Remove button at the foot of the side column, with the sheet it opens. Cancel or Escape returns the hand to the button. */
export function RemoveSlot({ plugin, onRemoved }: { plugin: Who; onRemoved: (left: Left[]) => void }) {
  const [asking, setAsking] = useState(false);
  const opener = useRef<HTMLSpanElement>(null);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const keep = () => {
    setAsking(false);
    setSaid(null);
    setTimeout(() => opener.current?.querySelector("button")?.focus(), 0);
  };
  const remove = (reload: () => void) => {
    if (busy) return;
    setBusy(true);
    setSaid(null);
    api<Removed>(`/plugins/${encodeURIComponent(plugin.name)}`, { method: "DELETE" })
      .then((done) => onRemoved(done.left ?? []))
      .catch((error: unknown) => { setSaid(`Not removed: ${errorText(error)}`); reload(); })
      .finally(() => setBusy(false));
  };
  return (
    <>
      {asking ? (
        <Suspense fallback={null}>
          <RemoveSheet plugin={plugin} busy={busy} said={said} onClose={keep} onRemove={remove} />
        </Suspense>
      ) : null}
      {/* The prototype's last card of the side column: the plugin's name in the button, in the stop colour, the width of the column. */}
      <span ref={opener} className="block [&>button]:w-full"><Button tone="stop" onClick={() => setAsking(true)}>{`Remove ${plugin.title}…`}</Button></span>
      <Said text={asking ? null : said} bad />
    </>
  );
}
