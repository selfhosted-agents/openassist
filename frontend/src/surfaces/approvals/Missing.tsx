/* What the number over the page counts that is no card: a connector that is installed and waits on a token, or on a folder (`lib/needsyou`, the same rule the badge and Today use).
 * Each is a row that opens its connector's page, where the token or the folder is given, so "2 waiting on you" over this page is never over a body that lists fewer.
 * A page with none, and one narrowed to a connector or a kind, draws nothing. */
import { Link } from "react-router-dom";

import { needsAFolder } from "../../kernel/lib/needsyou";
import type { Resource } from "../../kernel/lib/useResource";
import { Shown } from "../../kernel/ui/Shown";
import { MISSING } from "./words";

/** The fields of `GET /plugins` this section reads. */
export type Waiting = { name: string; title?: string; state?: string; needs_folder?: boolean };

/** The connectors that wait on the owner for a token or a folder, in the order the list gave them. A connector that waits on a token is listed for that, once. */
type Missed = { row: Waiting; says: string; to: string };

export const missingOf = (rows: readonly Waiting[] | null | undefined): Missed[] =>
  (Array.isArray(rows) ? rows : []).flatMap((row): Missed[] => {
    const path = `/plugins/${encodeURIComponent(row.name)}`;
    if (row.state === "needs_secret") return [{ row, says: MISSING.token, to: path }];
    return needsAFolder(row) ? [{ row, says: MISSING.folder, to: `${path}?pick=folder` }] : [];
  });

export function Missing({ plugins }: { plugins: Resource<Waiting[]> }) {
  const list = missingOf(plugins.data);
  if (!list.length) return null;
  return (
    <section aria-labelledby="missing-waiting" className="flex flex-col gap-2.5">
      <h2 id="missing-waiting" className="m-0 flex items-center gap-2 text-title font-semibold text-fg">{MISSING.title}</h2>
      <ul aria-label="connectors waiting for you" className="m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest">
        {list.map(({ row, says, to }) => (
          <li key={row.name} data-testid="missing-row" data-plugin={row.name} className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line px-4 py-3 first:border-t-0">
            <div className="min-w-0 flex-1 basis-56">
              <p className="m-0 text-ui font-medium text-fg [overflow-wrap:anywhere]"><Shown text={row.title || row.name} /></p>
              <p className="m-0 text-body text-fg-dim">{says}</p>
            </div>
            <Link to={to} className="text-body font-medium text-brand no-underline hover:underline">{MISSING.open}</Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
