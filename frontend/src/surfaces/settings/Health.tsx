/* `/settings/health`: one row per thing the assistant relies on, as `GET /health/checks` computes it (each service, the scheduler, the model of each job, memory search, each
 * plugin and each chat channel, the data folder's disk and the last backup), with the one fix under a row that is not ok (a link when the row says where it is made). `openassist doctor` prints the same rows. Unknown is a check that could not run from here: never drawn as ok. Not set is a choice nobody made, grey and no fault. */
import { Link } from "react-router-dom";
import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { Button, Page } from "../../kernel/ui/kit";
import { Loaded } from "../../kernel/ui/State";
import { Group, Item } from "./parts";

export type HealthRow = { id: string; name: string; state: "ok" | "warn" | "fail" | "unknown" | "unset"; sentence: string; fix?: string; to?: string };

const WORD: Record<HealthRow["state"], string> = { ok: "OK", warn: "Check", fail: "Not working", unknown: "Not known", unset: "Not set" };
const TONE: Record<HealthRow["state"], string> = { ok: "text-here", warn: "text-signal", fail: "text-stop", unknown: "text-fg-dim", unset: "text-fg-dim" };

export default function Health() {
  const checks = useResource<{ rows: HealthRow[] }>(() => api("/health/checks"), []);
  return (
    <Page title="Health" actions={<Button onClick={checks.reload}>Check again</Button>}>
      <div className="max-w-[var(--measure)]">
        <Loaded resource={checks} skeleton={8}>
          {(data) => (
            <Group label="health">
              {data.rows.map((row) => (
                <Item key={row.id} data-testid={`health-${row.id}`} title={row.name} desc={row.sentence}
                  below={row.fix ? <p className="m-0 font-mono text-meta text-fg-dim [overflow-wrap:anywhere]">Fix: {row.to ? <Link to={row.to} className="text-brand no-underline hover:underline">{row.fix}</Link> : row.fix}</p> : undefined}>
                  <span className={`text-meta font-medium ${TONE[row.state]}`}>{WORD[row.state]}</span>
                </Item>
              ))}
            </Group>
          )}
        </Loaded>
      </div>
    </Page>
  );
}
