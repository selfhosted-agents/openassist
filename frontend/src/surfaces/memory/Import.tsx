/* Memory › Import: carry notes in. A markdown folder is read in the browser (its `.md` notes and a
 * `questions.json`, nothing else leaves it), the Preview button says what an import would do and writes nothing, and Import writes under one trace after a snapshot,
 * so the toast's Undo takes the whole import back.
 *
 * Only what is built is drawn: a markdown folder. (An Obsidian vault and another assistant's export have no reader yet, so they have no card.) A folder with a
 * line that looks like a secret or an id is refused whole, with every reason, since a note on disk is read by the model on every turn. A line that reads like an
 * instruction ("always CC …", "from now on …") is not refused: the preview lists it by file and line, and an import holds it under Suggestions until it is kept. */
import { useRef, useState } from "react";
import { Link } from "react-router-dom";

import { api, ApiError } from "../../kernel/lib/api";
import { Icon } from "../../kernel/ui/Icon";
import { Button } from "../../kernel/ui/kit";
import { SetUpOnComputer } from "../../kernel/ui/SetUpOnComputer";

import { useMemory } from "./context";
import { PATH } from "./words";

type Layer = { files: number; added: number; held: number; present: number; conflicts: number; skipped: number };
/** `POST /memory/import[/plan]`: `core.memory.app.importer.ImportReport`. `held` is each line held for the owner, as `file:line: text`. */
type Report = { applied: boolean; snapshot: string; trace_id: string; layers: Record<string, Layer>;
                conflicts: string[]; conflicts_more: number; skipped: string[]; failed: string[]; held: string[] };
type Sent = { path: string; text: string };

const KEPT = (path: string) => path.endsWith(".md") || path === "questions.json";

/** The files a picked folder holds that an import reads, named from inside the folder. */
async function read(list: FileList): Promise<{ folder: string; files: Sent[] }> {
  const all = Array.from(list).map((file) => ({ file, parts: (file.webkitRelativePath || file.name).split("/") }));
  const folder = all[0]?.parts.length && all[0].parts.length > 1 ? all[0].parts[0]! : "";
  const kept = all.map(({ file, parts }) => ({ file, path: parts.slice(parts.length > 1 ? 1 : 0).join("/") })).filter(({ path }) => KEPT(path));
  return { folder, files: await Promise.all(kept.map(async ({ file, path }) => ({ path, text: await file.text() }))) };
}

const sum = (r: Report, key: keyof Layer) => Object.values(r.layers).reduce((n, l) => n + l[key], 0);
const lines = (n: number) => `${n} ${n === 1 ? "line" : "lines"}`;

export default function ImportTab() {
  const { say, changed } = useMemory();
  const [picked, setPicked] = useState<{ folder: string; files: Sent[] } | null>(null);
  const [plan, setPlan] = useState<{ of: Sent[]; report: Report } | null>(null);
  const [refused, setRefused] = useState<string[]>([]);
  const [failed, setFailed] = useState<string | null>(null);
  const [busy, setBusy] = useState<"plan" | "import" | null>(null);
  const [done, setDone] = useState<{ facts: number; held: number } | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const files = picked?.files ?? null;
  const report = plan && plan.of === files ? plan.report : null;
  const added = report ? sum(report, "added") : 0;
  const held = report ? report.held.length : 0;

  async function pick(list: FileList | null) {
    setPlan(null); setRefused([]); setFailed(null); setDone(null);
    setPicked(list && list.length ? await read(list) : null);
  }
  async function go<T>(kind: "plan" | "import", request: () => Promise<T>, then: (answer: T) => void) {
    setBusy(kind); setRefused([]); setFailed(null);
    try { then(await request()); }
    catch (e) {
      if (e instanceof ApiError && e.code === "refused") setRefused(e.message.split("\n").filter(Boolean));
      else setFailed(e instanceof ApiError ? e.message : "could not reach the server");
    } finally { setBusy(null); }
  }
  const dryRun = () => { setPlan(null); void go("plan", () => api<Report>("/memory/import/plan", { method: "POST", body: { files } }),
    (r) => setPlan({ of: files!, report: r })); };
  const doImport = () => go("import", () => api<Report>("/memory/import", { method: "POST", body: { files } }), (r) => {
    const n = sum(r, "added");
    say({ text: `Imported ${n} ${n === 1 ? "fact" : "facts"}.${r.snapshot ? " A snapshot was taken first." : ""}${r.held.length ? ` ${lines(r.held.length)} ${r.held.length === 1 ? "waits" : "wait"} under Suggestions.` : ""}`, trace: r.trace_id });
    setPlan(null); setDone({ facts: n, held: r.held.length }); changed();
  });

  return (
    <div>
      <SetUpOnComputer className="mt-4" what="Uploading and reviewing a folder of notes is done there." />
      <section aria-label="markdown folder" className="mt-4 rounded-l bg-surface p-5 shadow-rest">
        <p className="m-0 text-ui font-semibold text-fg">Markdown folder</p>
        <div className="mt-2 flex flex-wrap items-center gap-2.5">
          <span aria-live="polite" className={`min-h-10 min-w-48 max-w-sm flex-1 rounded-sm border border-line-ctl bg-surface px-3 py-2.5 font-mono text-body
            ${picked ? "text-fg" : "text-fg-dimmer"}`}>
            {picked ? `${picked.folder || "Chosen folder"} · ${picked.files.length} ${picked.files.length === 1 ? "file" : "files"}` : "No folder chosen"}
          </span>
          <input ref={input} type="file" multiple className="sr-only" aria-label="Notes folder" tabIndex={-1}
            onChange={(e) => void pick(e.target.files)} {...{ webkitdirectory: "" }} />
          <Button line onClick={() => input.current?.click()}>{picked ? "Choose another" : "Choose folder"}</Button>
        </div>
        <p className="m-0 mt-2 text-meta text-fg-dimmer">
          A memory folder has a <span className="font-mono">MEMORY.md</span> and its notes under <span className="font-mono">memory/</span> (days, areas, people). Only those <span className="font-mono">.md</span> notes and a <span className="font-mono">questions.json</span> are read, in your browser; nothing else leaves it.
        </p>

        <div className="mt-4 flex flex-wrap items-center gap-2.5">
          <Button primary busy={busy === "plan"} disabled={!files?.length || busy !== null} title="Choose a folder with notes in it first" onClick={dryRun}>Preview</Button>
          <span className="text-body italic text-fg-dimmer">Preview first; nothing is saved. A snapshot is taken before any real import.</span>
        </div>

        {failed ? <p role="alert" className="m-0 mt-3 text-ui text-stop">{failed}</p> : null}
        {refused.length ? (
          <div role="alert" className="mt-4 flex gap-3 rounded-m bg-stop-soft p-4 text-ui">
            <span aria-hidden="true" className="mt-0.5 text-stop"><Icon name="lock" size={16} /></span>
            <div className="min-w-0 flex-1">
              <p className="m-0 font-semibold text-stop">This folder was refused. Nothing was written.</p>
              <ul aria-label="reasons the folder was refused" className="m-0 mt-1.5 list-disc pl-5 font-mono text-meta text-fg">
                {refused.map((why) => <li key={why} className="break-words">{why}</li>)}
              </ul>
              {refused.some((why) => /:\d+\b/.test(why)) ? <p className="m-0 mt-2 text-fg-dim">A secret belongs in the <Link to="/vault" className="text-brand">Vault</Link>, not in a note.</p> : null}
            </div>
          </div>
        ) : null}

        {report ? (
          <div className="mt-5">
            <dl className="m-0 grid grid-cols-2 gap-3 nav:grid-cols-4">
              {([["notes read", sum(report, "files")], ["facts proposed", added], ["already known", sum(report, "present")],
                ["marked as conflicts", sum(report, "conflicts")]] as const).map(([label, n]) => (
                <div key={label} className="flex flex-col-reverse rounded-m bg-surface-2 p-3.5">
                  <dt className="text-body text-fg-dim">{label}</dt>
                  <dd className="m-0 text-sheet font-bold tnum text-fg">{n}</dd>
                </div>
              ))}
            </dl>
            {report.conflicts.length ? (
              <ul aria-label="conflicts" className="m-0 mt-3 list-none p-0 text-body text-fg">
                {report.conflicts.map((line) => <li key={line} className="py-0.5">{line}</li>)}
                {report.conflicts_more ? <li className="text-fg-dim">… and {report.conflicts_more} more, each marked in its note</li> : null}
              </ul>
            ) : null}
            {report.held.length ? (
              <div className="mt-3 rounded-m bg-surface-2 p-3.5 text-body text-fg">
                <p className="m-0 font-semibold">
                  {report.held.length === 1 ? "1 line is" : `${report.held.length} lines are`} held, not imported.
                </p>
                <p className="m-0 mt-1 text-fg-dim">
                  Each reads like an instruction, or is a note's question, and waits under <Link to={PATH.held} className="text-brand">Suggestions</Link> until you keep it. An imported line is never your instruction.
                </p>
                <ul aria-label="held lines" className="m-0 mt-2 list-none p-0 font-mono text-meta">
                  {report.held.map((line) => <li key={line} className="break-words py-0.5">{line}</li>)}
                </ul>
              </div>
            ) : null}
            {report.skipped.length ? (
              <ul aria-label="left out" className="m-0 mt-2 list-none p-0 text-body text-fg-dim">
                {report.skipped.map((line) => <li key={line} className="py-0.5">left out {line}</li>)}
              </ul>
            ) : null}
            <div className="mt-4 flex flex-wrap gap-2.5">
              <Button primary busy={busy === "import"} disabled={(!added && !held) || busy !== null}
                title="The preview found nothing new" onClick={() => void doImport()}>
                {added ? `Import ${added} ${added === 1 ? "fact" : "facts"}${held ? ` and hold ${held}` : ""}` : `Hold ${lines(held)}`}
              </Button>
              <Button ghost size="xs" onClick={() => setPlan(null)}>Discard</Button>
            </div>
          </div>
        ) : null}
        {done !== null ? (
          <p role="status" className="m-0 mt-4 text-ui text-fg-dim">
            Imported {done.facts} {done.facts === 1 ? "fact" : "facts"}. <Link to="/memory" className="text-brand">See them in Facts</Link>.
            {done.held ? <> {lines(done.held)} {done.held === 1 ? "waits" : "wait"} under <Link to={PATH.held} className="text-brand">Suggestions</Link>.</> : null}
          </p>
        ) : null}
      </section>
    </div>
  );
}
