/* What the rail's Sentinel card says, from the reads the product already has. The sentinel is asked about every plugin when the list is read
 * (`GET /plugins`): a row it could not read says `sentinel: "unreachable"`. The rooms are the broker's own list (`GET /rooms`, the rooms running
 * now), read again when a run starts or ends, since a room starts on its plugin's first use; a broker that could not be asked leaves the count
 * unknown ("rooms not read"), never zero. Whether anything is working is the live stream's own `busy` count (runs, operations and jobs in flight).
 *
 * The card says "on" only when a row shows the sentinel answered: a whole plugin (it has a server) without the `unreachable` mark. With no
 * plugin, or only rows the console could not read whole, nothing was asked of it, so the card says that rather than that the sentinel answered.
 * A read that failed is said, and is not drawn as a sentinel that is on. */
import { api } from "./api";
import { useRevision, useStream } from "./stream";
import { useResource } from "./useResource";

export type Sentinel =
  | { state: "reading" | "unread" | "silent" | "unasked" }
  | { state: "on"; /** Rooms running now; null when the broker could not say. */ rooms: number | null; working: boolean };

type Row = { state?: string; sentinel?: string; servers?: unknown };

/** A row the sentinel was asked about and answered: the page is of a whole plugin (a server), and the console did not mark it unreachable. */
const answered = (row: Row): boolean => row.sentinel !== "unreachable" && Array.isArray(row.servers) && row.servers.length > 0;

export function useSentinel(): Sentinel {
  const approvals = useRevision("approvals");
  const { counts } = useStream();
  const read = useResource<Row[]>(() => api<Row[]>("/plugins").then((rows) => {
    if (!Array.isArray(rows)) throw new Error("the answer was not a list of connectors");
    return rows;
  }), [approvals]);
  const runs = useRevision("runs");
  const live = useResource<unknown[]>(() => api<unknown[]>("/rooms").then((rows) => {
    if (!Array.isArray(rows)) throw new Error("the answer was not a list of sandboxes");
    return rows;
  }), [approvals, runs]);
  if (read.error) return { state: "unread" };
  if (read.data === null) return { state: "reading" };
  if (read.data.some((row) => row.sentinel === "unreachable")) return { state: "silent" };
  if (!read.data.some(answered)) return { state: "unasked" };
  return { state: "on", rooms: live.data ? live.data.length : null, working: Number(counts.busy || 0) > 0 };
}
