/* Models — which model does each job, and where your words go. It leads with the one decision, the main model (the chat chain: "Choose a model" while it is empty,
 * `NoMainModel`), and folds the rest under "More model jobs", closed: the background tasks, the other jobs (each on one model of yours: `JobRow`), the page reader
 * the safety check (`SideJobs`, with one tap that puts every side job on the chat model) and the memory embedder, and the providers behind them (presets and a custom endpoint). A job is a role the owner points at any model, never a place: each row names the
 * model it uses and what the default is. The day's cap and today's spend are on Activity's Usage tab. Levers come from `GET /settings` and are written through
 * `PUT /settings`, their one writer; a role's `choices` come from `GET /models/roles`, so a forgotten provider's models read as gone. */
import { useEffect, type ReactNode } from "react";
import { useLocation } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { useModelChoices } from "../../kernel/lib/modelchoice";
import { reviewerPlace, reviewerWords } from "../../kernel/lib/words";
import { answered, useResource } from "../../kernel/lib/useResource";
import { Button, Fold, Page } from "../../kernel/ui/kit";
import { Loaded } from "../../kernel/ui/State";
import { Said } from "../../kernel/ui/feedback";
import type { Save, Setting, SettingsPayload } from "../settings/parts";
import { ChainRow } from "../../kernel/ui/ChainRow";
import { JOBS, JobRow } from "./JobRow";
import { AUTO_LINE, firstClause, leadLine, type Providers as Catalog, type Role } from "./parts";
import { EmbedderRow, type EmbedderHealth } from "./EmbedderRow";
import { NoMainModel } from "./MainModel";
import { Providers } from "./Providers";
import { ReaderRow } from "./ReaderRow";
import { ChosenNotes, RoleTable, type Chosen, type Resolved } from "./RoleTable";
import { ReviewerRow, SideJobs } from "./SideJobs";

/** A heading over its list, and the one sentence under it that says what the list is. */
function Section({ id, title, note, titleAttr, children }: {
  id: string; title: string; note?: string; titleAttr?: string; children: ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="flex flex-col gap-2.5">
      <h2 id={id} className="m-0 text-title font-semibold text-fg">{title}</h2>
      {children}
      {note ? <p className="m-0 text-meta italic text-fg-dimmer" title={titleAttr}>{note}</p> : null}
    </section>
  );
}

const PLATE = "overflow-hidden rounded-card bg-surface p-0 shadow-rest";

/** The sections inside "More model jobs": a link to one (a trace's side call, `kernel/lib/sidecalls.sideCallSetting`) opens the fold on it. */
const FOLDED = new Set(["side-jobs", "background-tasks", "other-jobs", "page-reader", "safety-check", "memory-search"]);

export default function Models() {
  const settings = useResource<SettingsPayload>(() => api<SettingsPayload>("/settings"), []);
  /* The models the menus list, for where the reviewer's pick runs: Utility's sentence is Settings › Safety's, from the same lever (`kernel/lib/reviewerWords`). */
  const choices = useModelChoices();
  const roles = useResource<Role[]>(() => api<Role[]>("/models/roles"), []);
  /* Who answers each job now (`RoleTable`), and the chat chain's backups the owner never kept (`held_back`), which its row says do not answer. */
  const resolved = useResource<Resolved[]>(() => api<Resolved[]>("/models/resolved"), []);
  const answering = Array.isArray(resolved.data) ? resolved.data : [];
  /* What the vault's list of chosen models needs from the owner (`ChosenNotes`). */
  const chosen = useResource<Chosen>(() => api<Chosen>("/models/chosen"), []);
  const target = useLocation().hash.slice(1);
  const providers = useResource<Catalog>(() => api<Catalog>("/providers"), []);
  const embedderHealth = useResource<EmbedderHealth>(() => api<EmbedderHealth>("/memory/embedder"), []);
  /* What the router can and cannot serve, for the pickers that hide the ones it cannot. A read that fails hides nothing. */
  /* OPENING THE PAGE ASKS EVERY PROVIDER WHAT IT SERVES NOW, once, so a key added since the last listing shows its models without a button
     (`POST /models/refresh`; it keeps a full list over an empty answer and fails no one). Best effort: the page reads the lists it had meanwhile. */
  useEffect(() => {
    let live = true;
    api("/models/refresh", { method: "POST" }).then(() => { if (live) { roles.reload(); embedderHealth.reload(); } }).catch(() => undefined);
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const byKey = new Map((settings.data?.settings || []).map((s) => [s.key, s]));
  const role = (name: Role["role"]) => roles.data?.find((r) => r.role === name);
  /* The lever, offering what the role says is listed now; the lever's own choices when the roles
     could not be read, so a failed read never empties a picker. */
  const lever = (key: string, from?: Role): Setting | undefined => {
    const row = byKey.get(key);
    return row && from ? { ...row, choices: from.choices } : row;
  };
  const saveAll = (values: Record<string, unknown>) =>
    api("/settings", { method: "PUT", body: { values } })
      .then(() => { settings.reload(); roles.reload(); resolved.reload(); chosen.reload(); embedderHealth.reload(); });  // the health is the chosen embedder's
  const save: Save = (key, value) => saveAll({ [key]: value });
  /* A LINK TO ONE ROW lands on it once the levers are drawn. */
  const drawn = Boolean(settings.data);
  useEffect(() => {
    if (drawn && target) document.getElementById(target)?.scrollIntoView?.({ block: "start" });
  }, [drawn, target]);
  const chain = lever("models.chain", role("chat"));
  const reader = lever("models.reader_class", role("reader"));
  const reviewer = byKey.get("models.reviewer");
  const background = lever("models.background", role("background"));
  const jobs = JOBS.map((job) => ({ job, row: byKey.get(job.key) })).filter((one): one is { job: (typeof JOBS)[number]; row: Setting } => one.row !== undefined);
  const embedderOn = byKey.get("models.embedder_on");
  const catalog = providers.data?.providers;
  /* A job put back to its default: the lever is cleared, not written (`DELETE /settings/<key>`). */
  const reset = (key: string) => () => api(`/settings/${encodeURIComponent(key)}`, { method: "DELETE" }).then(() => { settings.reload(); roles.reload(); });
  /* A clause of the lever's help, the rest kept as the line's title. */
  const help = (row: Setting) => ({ note: firstClause(row.help), titleAttr: row.help });
  return (
    <Page title="Models" subtitle={leadLine(answered(choices.chain))}>
      <div className="flex flex-col gap-8">
        <Loaded resource={settings} skeleton={4} skeletonShape="row">
          {() => (<>
            {roles.error ? (
              <div className="flex flex-wrap items-baseline gap-2">
                <Said text={`the model roles did not load: ${roles.error}`} bad />
                <Button size="xs" onClick={roles.reload}>Retry</Button>
              </div>
            ) : null}
            {chain ? (
              <Section id="chat-chain" title="Main model" {...help(chain)}>
                {Array.isArray(chain.value) && chain.value.length ? <ChainRow row={chain} save={save} name="chat chain" providers={catalog} held={answering.find((r) => r.role === "chat")?.held_back} />
                  : <NoMainModel row={chain} save={save} providers={catalog} />}
              </Section>
            ) : null}
            <Section id="who-answers" title="Who answers now" note="Each job, the model that answers it right now, and why. Change a job below.">
              {answering.length || chosen.data?.offers?.length ? <p data-testid="auto-line" className="m-0 text-meta text-fg-dim">{AUTO_LINE}</p> : null}
              <ChosenNotes chosen={chosen.data ?? null} changed={() => { settings.reload(); roles.reload(); resolved.reload(); chosen.reload(); }} />
              <RoleTable rows={answering} save={save} />
            </Section>
            {background || jobs.length || reader || embedderOn ? (
              /* THE OTHER JOBS FOLD, closed: each has a default that works, so a person setting up has one decision on this page (the main model). Every control is the same
                 one, mounted and hidden, so nothing about how each behaves changes. */
              <Fold label="More model jobs" testId="more-model-jobs" defaultOpen={FOLDED.has(target)}>
                <p className="m-0 mb-4 mt-1 text-body text-fg-dim">Background tasks, utility, summariser, page reader, safety check and memory search. Each works on its default until you change it.</p>
                <div className="flex flex-col gap-8">
                  <Section id="side-jobs" title="Side jobs">
                    <ul className={`m-0 list-none ${PLATE}`}>
                      <SideJobs chain={chain} byKey={byKey} saveAll={saveAll} />
                    </ul>
                  </Section>
                  {background ? (
                    <Section id="background-tasks" title="Background tasks" {...help(background)}>
                      <ChainRow row={background} save={save} name="background chain" withHealth={false} providers={catalog} autoMeans={role("background")?.auto_means} />
                    </Section>
                  ) : null}
                  {jobs.length ? (
                    <Section id="other-jobs" title="Other jobs">
                      <ul className={`m-0 list-none ${PLATE}`}>
                        {jobs.map(({ job, row }) => <JobRow key={job.key} row={row} job={job} save={save} reset={reset(job.key)} providers={catalog}
                          does={job.key === "models.utility" ? reviewerWords(reviewerPlace(byKey.get("models.reviewer")?.value, choices.models.data?.data ?? [])).utility : undefined} />)}
                      </ul>
                    </Section>
                  ) : null}
                  {reader ? (
                    <Section id="page-reader" title="Page reader">
                      <ul className={`m-0 list-none ${PLATE}`}>
                        <ReaderRow row={reader} save={save} />
                      </ul>
                    </Section>
                  ) : null}
                  {reviewer ? (
                    <Section id="safety-check" title="Safety check">
                      <ul className={`m-0 list-none ${PLATE}`}>
                        <ReviewerRow lever={reviewer} save={save} />
                      </ul>
                    </Section>
                  ) : null}
                  {embedderOn ? (
                    <Section id="memory-search" title="Memory search">
                      <ul className={`m-0 list-none ${PLATE}`}>
                        <EmbedderRow on={embedderOn} model={byKey.get("models.embedder")} save={save} health={embedderHealth.data} />
                      </ul>
                    </Section>
                  ) : null}
                </div>
              </Fold>
            ) : null}
          </>)}
        </Loaded>
        <Section id="providers" title="Providers" note="Keys live in the Vault. The vault service makes every model call; the agent never holds a key.">
          <Providers providers={providers} chain={chain} onChain={(value) => save("models.chain", value)} onChanged={roles.reload} onListed={roles.reload} />
        </Section>
      </div>
    </Page>
  );
}
