/* Settings › Data: Backup and Restore, as the prototype draws them, and as the walls let them be.
 *
 * Back up now seals the notes, their write trail and the rules the owner approved into one file in the folder they mounted (`POST /backup`), under a passphrase typed twice and
 * kept nowhere. The vault is not in it: the console does not mount it, so a backup from here holds no credential, and the sheet says so. The console has no route out, so
 * "the folder" is a folder of this machine; with none mounted the row says how to mount one and the button is off.
 *
 * Restore opens a file with its passphrase and reads it through (`POST /backup/restore`), so a wrong passphrase or a damaged file is found while everything runs, and says what is
 * in it. It does not restore: the restore writes over the folders this page is reading from, so it runs with the stack down, from the machine (`deploy/restore.sh`, the
 * passphrase on its standard input). The last step gives that command with the file's name in it, and Check restore says how many of the notes the file holds are on disk now
 * exactly as the file has them, which is the one evidence the page has that it ran. */
import { useState } from "react";

import { api } from "../../kernel/lib/api";
import { ago, bytes as size } from "../../kernel/lib/format";
import { useResource } from "../../kernel/lib/useResource";
import { Field } from "../../kernel/ui/Field";
import { Icon } from "../../kernel/ui/Icon";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Button } from "../../kernel/ui/kit";
import { Sheet } from "../../kernel/ui/Sheet";
import { Item } from "./parts";

type Entry = { name: string; bytes: number; at_ms: number };
export type BackupState = { folder: { ready: boolean; says: string | null }; holds: string[]; left_out: string[]; files: Entry[] };
type Counts = { files: number; bytes: number };
export type Staged = {
  staged: { name: string; at_ms: number; volumes: Record<string, Counts> } | null;
  restarted?: boolean;
  compared?: { checked: number; matched: number; missing: number; differ: number; already: number };
};
type Made = { name: string; bytes: number; files: Record<string, number>; at_ms: number };

const VOLUME_WORDS: Record<string, string> = { memory: "notes", memwrite: "write trail", policy: "approved rules", secrets: "the vault" };

/** What a file holds, in the words a person uses for each volume: `128 notes · 12 write trail · 3 approved rules`. */
export const holding = (volumes: Record<string, number | Counts>): string =>
  Object.entries(volumes).map(([name, v]) => `${typeof v === "number" ? v : v.files} ${VOLUME_WORDS[name] ?? name}`).join(" · ");

const NOTE = "m-0 text-body text-fg-dim";

function BackUp({ onClose, onMade }: { onClose: () => void; onMade: () => void }) {
  const [pass, setPass] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<string | null>(null);
  const [made, setMade] = useState<Made | null>(null);
  const go = () => {
    setBusy(true);
    setRefused(null);
    api<Made>("/backup", { method: "POST", body: { passphrase: pass, again } })
      .then((row) => { setMade(row); setPass(""); setAgain(""); onMade(); })
      .catch((e: unknown) => setRefused(errorText(e)))
      .finally(() => setBusy(false));
  };
  if (made) {
    return (
      <Sheet title="Backed up" place="center" onClose={onClose} description="The file is in the folder you mounted.">
        <div className="flex flex-col gap-3 p-4">
          <p className="m-0 text-ui text-fg">{made.name}</p>
          <p className={NOTE}>{`${size(made.bytes)} · ${holding(made.files)}. It opens with the passphrase you typed and nothing else: there is no way to get the contents back without it.`}</p>
          <div className="flex justify-end"><Button primary onClick={onClose}>Done</Button></div>
        </div>
      </Sheet>
    );
  }
  return (
    <Sheet title="Back up now" place="center" onClose={onClose}
      description="Your notes, their write trail and the rules you approved, sealed into one file in the folder you mounted.">
      <form className="flex flex-col gap-3 p-4" onSubmit={(e) => { e.preventDefault(); if (!busy && pass && again) go(); }}>
        <Field label="Passphrase" type="password" autoComplete="new-password" value={pass} hint="8 characters or more. It is kept nowhere." onChange={(e) => setPass(e.target.value)} />
        <Field label="Passphrase again" type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} />
        <p className={NOTE}>The vault is not in it: its credentials never leave it. Backing up from the machine (bash deploy/backup.sh) includes them.</p>
        <Said text={refused} bad />
        <div className="flex justify-end gap-2">
          <Button ghost size="xs" onClick={onClose}>Cancel</Button>
          <Button primary type="submit" busy={busy} busyLabel="Sealing…" disabled={!pass || !again} title="type the passphrase twice">Back up</Button>
        </div>
      </form>
    </Sheet>
  );
}

/** The command, with the file's own name in it: the script every install has (a release has no `make`), run from the install folder, on the folder the compose file mounts; both paths follow `OPENASSIST_DIR` and `OPENASSIST_HOME` when the owner set them. The project is the part of the name before its stamp (`deploy/backup.sh` and this page both name a file that way). */
export const restoreCommand = (file: string): string => `cd "\${OPENASSIST_DIR:-$HOME/openassist}" && OPENASSIST_PROJECT=${file.replace(/-\d{8}T\d{6}Z\.tar\.enc$/, "")} bash deploy/restore.sh "\${OPENASSIST_HOME:-$HOME/.openassist}/backups/${file}" < passphrase.txt`;

function Finish({ staged, onClose, onAgain, onForget }: { staged: Staged; onClose: () => void; onAgain: () => void; onForget: () => void }) {
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null);
  const [now, setNow] = useState(staged);
  const [busy, setBusy] = useState(false);
  const record = now.staged!;
  const command = restoreCommand(record.name);
  const copy = () => {
    setSaid(null);
    (navigator.clipboard?.writeText(command) ?? Promise.reject(new Error("this browser would not copy it")))
      .then(() => setSaid({ text: "Copied." }))
      .catch((e: unknown) => setSaid({ text: `Not copied: ${errorText(e)}`, bad: true }));
  };
  const check = () => {
    setBusy(true);
    setSaid(null);
    api<Staged>("/backup/restore").then(setNow).catch((e: unknown) => setSaid({ text: `Could not check: ${errorText(e)}`, bad: true })).finally(() => setBusy(false));
  };
  const c = now.compared;
  /* A restore shows only in what changed since the file was staged: notes that already matched then say nothing about whether it ran. */
  const verdict = !c || c.checked === 0 ? "This file holds no notes to compare, so the page cannot say whether it ran."
    : c.already === c.checked && c.matched === c.checked ? `All ${c.checked} notes checked already were as the file has them when it was staged, so the page cannot say whether the restore ran.`
    : c.matched === c.checked ? `Restored: all ${c.checked} notes checked are exactly as the file has them.`
    : c.matched === 0 ? `Not restored yet: none of the ${c.checked} notes checked is as the file has it.`
    : c.matched > c.already ? `${c.matched} of ${c.checked} notes checked are as the file has them now, ${c.already} were when it was staged. A note changed since the restore differs.`
    : `${c.matched} of ${c.checked} notes checked are as the file has them, no more than when it was staged. A note changed since differs, and so does one the restore has not reached.`;
  return (
    <div className="flex flex-col gap-3 p-4">
      <p className="m-0 text-ui text-fg">{`${record.name} opened and is staged. Nothing on this machine has changed yet.`}</p>
      <p className={NOTE}>{`It holds ${holding(record.volumes)}. The restore writes them over what is here: a note written since stays, a file of the same name is replaced, nothing is deleted. Client tokens and the job ledger are never put back, so a token you revoked stays revoked. It runs with OpenAssist stopped, so it is run from the machine, not from this page:`}</p>
      <div className="flex items-start gap-2 rounded-in bg-surface-2 px-3 py-2.5 font-mono text-meta text-fg">
        <span className="min-w-0 flex-1 select-all [overflow-wrap:anywhere]" data-testid="restore-command">{command}</span>
        <Button size="xs" ghost label="Copy the restore command" onClick={copy}><Icon name="copy" size={12} />Copy</Button>
      </div>
      <p className={NOTE}>The passphrase goes in on standard input and is not in that command. The script stops the stack, puts the files back, starts it again and rebuilds the search index.</p>
      <div className="rounded-in border border-line px-3 py-2.5" role="status">
        <p className="m-0 text-ui text-fg" data-testid="restore-verdict">{verdict}</p>
        {now.restarted !== undefined ? <p className="m-0 mt-1 text-meta text-fg-dimmer">{now.restarted ? "OpenAssist has restarted since this was staged." : "OpenAssist has not restarted since this was staged."}</p> : null}
      </div>
      <Said text={said?.text ?? null} bad={said?.bad} />
      <div className="flex flex-wrap justify-end gap-2">
        <Button ghost size="xs" onClick={onForget}>Forget this</Button>
        <Button ghost size="xs" onClick={onAgain}>Choose another file</Button>
        <Button size="xs" busy={busy} onClick={check}><Icon name="refresh" size={12} />Check restore</Button>
        <Button primary onClick={onClose}>Done</Button>
      </div>
    </div>
  );
}

function Restore({ state, first, onClose, onChanged }: { state: BackupState; first: Staged; onClose: () => void; onChanged: () => void }) {
  const [staged, setStaged] = useState<Staged>(first);
  const [picking, setPicking] = useState(false);
  const [file, setFile] = useState(state.files[0]?.name ?? "");
  const [pass, setPass] = useState("");
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<string | null>(null);
  const check = () => {
    setBusy(true);
    setRefused(null);
    api<Staged>("/backup/restore", { method: "POST", body: { file, passphrase: pass } })
      .then((row) => { setStaged(row); setPicking(false); setPass(""); onChanged(); })
      .catch((e: unknown) => setRefused(errorText(e)))
      .finally(() => setBusy(false));
  };
  const forget = () => { api("/backup/restore", { method: "DELETE" }).then(() => { setStaged({ staged: null }); onChanged(); }).catch((e: unknown) => setRefused(errorText(e))); };
  const body = staged.staged && !picking ? <Finish staged={staged} onClose={onClose} onAgain={() => setPicking(true)} onForget={forget} /> : (
    <form className="flex flex-col gap-3 p-4" onSubmit={(e) => { e.preventDefault(); if (!busy && file && pass) check(); }}>
      <div role="radiogroup" aria-label="Backup file" className="card m-0 overflow-hidden p-0">
        {state.files.map((f) => (
          <button key={f.name} type="button" role="radio" aria-checked={file === f.name} onClick={() => setFile(f.name)}
            className="flex min-h-14 w-full cursor-pointer items-center gap-3 border-0 border-t border-line bg-transparent px-4 py-3 text-left first:border-t-0 hover:bg-surface-2">
            <span aria-hidden="true" className={`grid size-5 shrink-0 place-items-center rounded-pill border-2 ${file === f.name ? "border-brand" : "border-line-hi"}`}>
              {file === f.name ? <i className="block size-2.5 rounded-pill bg-brand" /> : null}
            </span>
            <span className="min-w-0 flex-1">
              <b className="block text-ui font-semibold text-fg [overflow-wrap:anywhere]">{f.name}</b>
              <span className="block text-body text-fg-dimmer">{`${size(f.bytes)} · ${ago(f.at_ms)}`}</span>
            </span>
          </button>
        ))}
      </div>
      <Field label="Its passphrase" type="password" autoComplete="off" value={pass} hint="Used to read the file now and kept nowhere." onChange={(e) => setPass(e.target.value)} />
      <Said text={refused} bad />
      <div className="flex justify-end gap-2">
        <Button ghost size="xs" onClick={staged.staged ? () => setPicking(false) : onClose}>{staged.staged ? "Back" : "Cancel"}</Button>
        <Button primary type="submit" busy={busy} busyLabel="Reading…" disabled={!file || !pass} title="choose a file and type its passphrase">Check the file</Button>
      </div>
    </form>
  );
  return <Sheet title="Restore" place="center" onClose={onClose} description="Check a backup opens, then run the restore from the machine. Nothing is changed by checking.">{body}</Sheet>;
}

export function BackupRows() {
  const state = useResource<BackupState>(() => api<BackupState>("/backup"), []);
  const [asking, setAsking] = useState<"backup" | "restore" | null>(null);
  const [staged, setStaged] = useState<Staged | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const data = state.data;
  const ready = data?.folder.ready ?? false;
  const last = data?.files[0];
  const openRestore = () => {
    setSaid(null);
    api<Staged>("/backup/restore").then((row) => { setStaged(row); setAsking("restore"); }).catch((e: unknown) => setSaid(`Could not read what was staged: ${errorText(e)}`));
  };
  const why = state.error ? `The backup folder could not be read: ${state.error}` : data && !ready ? data.folder.says : null;
  return (
    <>
      <Item id="set-backup" title="Backup"
        desc={why ?? (last ? `Your notes and settings, locked with a passphrase · last ${last.name} · ${size(last.bytes)} · ${ago(last.at_ms)}`
          : data ? "Your notes and settings, locked with a passphrase, into the folder you mounted. None yet." : "Reading the backup folder…")}
        below={data ? <>{data.left_out.slice(0, 2).map((line) => <p key={line} className="m-0 mt-1 text-meta text-fg-dimmer">{line}</p>)}</> : null}>
        <Button size="xs" line disabled={!ready} title={ready ? undefined : "No backup folder to write to"} onClick={() => setAsking("backup")}>Back up now</Button>
      </Item>
      <Item id="set-restore" title="Restore" desc="From a backup made here or with deploy/backup.sh. Checks the file, then gives the command to run from the machine." below={<Said text={said} bad />}>
        <Button size="xs" ghost disabled={!ready || !data?.files.length} title={!ready ? "No backup folder to read" : data?.files.length ? undefined : "No backup file in the folder yet"} onClick={openRestore}>Restore…</Button>
      </Item>
      {asking === "backup" ? <BackUp onClose={() => setAsking(null)} onMade={state.reload} /> : null}
      {asking === "restore" && data && staged ? <Restore state={data} first={staged} onClose={() => setAsking(null)} onChanged={state.reload} /> : null}
    </>
  );
}
