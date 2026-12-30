/* The folder each path a plugin declared is given (`docs/specs/plugins.md`), as the Folders row of its Access card. A browser cannot read a path off a file dialog, so the folder is
 * typed or picked from the browse sheet (`FolderSheet`); the mode is chosen within what the plugin declared. The settings route replaces the plugin's whole list (`PUT
 * /plugins/{name}/settings {files}`), so a save is built from a read made just before it, never from the copy on the page, and a refusal is
 * shown in the server's words. The folder itself is checked by the broker at the next start, not here. A folder slot (`many`) is no folder: its row adds one
 * (`POST /plugins/{name}/folders`) and each folder it holds is a row of its own that can be changed or taken back (`DELETE`), by the same rules. A folder taken back is said so in a
 * toast with an Undo, which adds it again with the access it had: the row is gone by then, so the toast and what a failed Undo says belong to the list. */
import { useEffect, useState } from "react";
import type { FormEvent } from "react";

import { api } from "../../kernel/lib/api";
import { folderPayload as payload } from "../../kernel/lib/folderRows";
import { Button } from "../../kernel/ui/kit";
import { Field } from "../../kernel/ui/Field";
import { Said, errorText, notSaved } from "../../kernel/ui/feedback";
import { Toast } from "../../kernel/ui/Toast";
import { Browse } from "./FolderInput";
import { Seg } from "../../kernel/ui/Seg";
import { Shown } from "../../kernel/ui/Shown";
import type { Folder, Mode, PluginDetail } from "./types";
import { HIGH_FOLDERS, MODE_WORD } from "./words";

const NEEDS_A_FOLDER = "Pick a folder.";
const NEEDS_A_WHOLE_PATH = "Write the whole path on this machine, starting with /.";

function Editor({ plugin, title, folder, high, onSaved, onClose }: {
  plugin: string; title: string; folder: Folder; high: boolean; onSaved: (rows: Folder[]) => void; onClose: () => void;
}) {
  /* A slot's row adds a folder under it; any other row is changed in place. */
  const adding = folder.many === true;
  const [dir, setDir] = useState(folder.host_dir ?? "");
  /* Read-only until widened: a first folder starts with the least reach. */
  const [mode, setMode] = useState<Mode>(folder.host_dir ? folder.mode : "ro");
  const [busy, setBusy] = useState(false);
  const [invalid, setInvalid] = useState<string | null>(null);
  const [said, setSaid] = useState<string | null>(null);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    const typed = dir.trim();
    /* One red line at a time: the server's last refusal goes when the box is checked again, so it never stands beside the box's own. */
    setSaid(null);
    setInvalid(!typed ? NEEDS_A_FOLDER : typed.startsWith("/") ? null : NEEDS_A_WHOLE_PATH);
    if (!typed || !typed.startsWith("/")) return;
    setBusy(true);
    setSaid(null);
    const base = `/plugins/${encodeURIComponent(plugin)}`;
    /* Read again first: the list replaces whatever is stored, so a folder another tab saved meanwhile is kept, not overwritten by this
       page's older copy. What is left is the moment between this read and the write, which only a version on the route can close. A folder added to a slot
       is one write the route makes on what it reads itself. */
    (adding
      ? api<{ files: Folder[] }>(`${base}/folders`, { method: "POST", body: { host_dir: typed, ...(mode === folder.ceiling ? {} : { mode }) } })
      : api<PluginDetail>(base)
        .then((fresh) => {
          const held = fresh.files ?? [];
          if (!held.some((r) => r.path === folder.path)) throw new Error(`it no longer declares ${folder.path}`);
          return api<{ files: Folder[] }>(`${base}/settings`, { method: "PUT", body: { files: payload(held, folder.path, typed, mode) } });
        }))
      .then((done) => { onSaved(done.files); onClose(); })
      .catch((e: unknown) => setSaid(notSaved(e)))
      .finally(() => setBusy(false));
  };

  return (
    <form aria-label={adding ? `Add a folder to ${folder.path}` : `Folder for ${folder.path}`} onSubmit={submit} className="mt-2 flex flex-col gap-3">
      <div className="flex flex-wrap items-start gap-2">
        <Field label={adding ? "Folder to add" : `Folder for ${folder.path}`} mono value={dir} error={invalid} placeholder="the full path on this machine"
          className="min-w-[12rem] flex-1" hint={adding ? `${title} sees it as ${folder.path}/ and the folder's name.` : `${title} sees it as ${folder.path}.`}
          onChange={(e) => { setDir(e.target.value); setInvalid(null); setSaid(null); }} />
        <span className="pt-6"><Browse who={title} label={`Browse for ${folder.path}`} from={dir} onPick={setDir} /></span>
      </div>
      {folder.ceiling === "rw" ? (
        <div className="flex flex-col items-start gap-1">
          <Seg small label={`Access to ${folder.path}`} value={mode} onChange={setMode}
            options={[{ key: "ro", label: MODE_WORD.ro }, { key: "rw", label: MODE_WORD.rw, disabled: high, hint: high ? HIGH_FOLDERS : undefined }]} />
          {high ? <p className="m-0 text-meta text-fg-dim">{HIGH_FOLDERS}</p> : null}
        </div>
      ) : <p className="m-0 text-meta text-fg-dim">{MODE_WORD.ro}: the connector declared it so</p>}
      <div className="flex gap-2">
        <Button size="xs" primary type="submit" busy={busy} busyLabel="Saving…">Save</Button>
        <Button size="xs" ghost onClick={onClose}>Cancel</Button>
      </div>
      <Said text={said} bad />
    </form>
  );
}

function FolderRow({ plugin, title, folder, held, high, onSaved, onTakenBack, opened = false }: {
  plugin: string; title: string; folder: Folder; held: number; high: boolean; onSaved: (rows: Folder[]) => void; onTakenBack: (folder: Folder) => void;
  /** Open on the picker: the row Install sends a plugin with no folder to. */
  opened?: boolean;
}) {
  const [editing, setEditing] = useState(opened);
  const [taking, setTaking] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const verb = folder.many ? "Add a folder…" : folder.host_dir ? "Change…" : "Pick a folder…";
  /* A folder of a slot goes back by its room path; the route answers the page's list as it stands. */
  const takeBack = () => {
    if (taking) return;
    setTaking(true);
    setSaid(null);
    api<{ files: Folder[] }>(`/plugins/${encodeURIComponent(plugin)}/folders?path=${encodeURIComponent(folder.path)}`, { method: "DELETE" })
      .then((done) => { onSaved(done.files); onTakenBack(folder); })
      .catch((e: unknown) => setSaid(`Not taken back: ${errorText(e)}`))
      .finally(() => setTaking(false));
  };
  return (
    <li className="border-t border-line py-3 first:border-0 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <span className="min-w-0 font-mono text-meta text-fg [overflow-wrap:anywhere]">
          <Shown text={folder.many ? `Folders you add${folder.max ? ` · ${held} of ${folder.max} added` : ""}`
            : folder.host_dir ? `${folder.host_dir} → ${folder.path} · ${MODE_WORD[folder.mode]}`
            : `No folder yet · nothing is mounted at ${folder.path}`} />
        </span>
        {editing ? null : (
          <span className="flex gap-2">
            <Button size="xs" label={folder.many ? `${verb} to ${folder.path}` : `${verb} for ${folder.path}`}
              disabled={folder.many && folder.max !== undefined && held >= folder.max}
              title={folder.many && folder.max !== undefined && held >= folder.max ? `It takes at most ${folder.max} folders. Take one back to add another.` : undefined}
              onClick={() => setEditing(true)}>{verb}</Button>
            {folder.slot ? <Button size="xs" label={`Take back ${folder.host_dir ?? folder.path}`} busy={taking} busyLabel="Taking back…" onClick={takeBack}>Take back</Button> : null}
          </span>
        )}
      </div>
      <Said text={said} bad />
      {editing ? <Editor plugin={plugin} title={title} folder={folder} high={high} onSaved={onSaved} onClose={() => setEditing(false)} /> : null}
    </li>
  );
}

/** The folders a plugin was given, as the value of the Access card's Folders row: one row for each path it declared, each changed or taken back in place. */
export function FolderRows({ plugin, pick = false }: { plugin: PluginDetail; pick?: boolean }) {
  const given = plugin.files ?? [];
  /* The answer to the last save, until the page is read again and its own list replaces it. WHAT THE PAGE HELD IS COMPARED BY ITS ROWS, not by the
     object: a save that asks for the password waits on the sheet, the page is read again meanwhile with the same rows, and a save matched by object
     was dropped, so the folder just added was not drawn until a reload. */
  const held = JSON.stringify(given);
  const [saved, setSaved] = useState<{ from: string; rows: Folder[] } | null>(null);
  /* Dropped for good once the page's rows change: a later read that lands back on the old rows (a removal in another tab) must not bring it back. */
  useEffect(() => { if (saved && saved.from !== held) setSaved(null); }, [held, saved]);
  const rows = saved && saved.from === held ? saved.rows : given;
  const [undo, setUndo] = useState<Folder | null>(null);
  const [trouble, setTrouble] = useState<string | null>(null);
  /* Add the folder again with the access it had, always said: a mode left out means the plugin's ceiling, which may have moved since the folder was taken back. */
  const putBack = (folder: Folder) => {
    setUndo(null);
    setTrouble(null);
    api<{ files: Folder[] }>(`/plugins/${encodeURIComponent(plugin.name)}/folders`, { method: "POST", body: { host_dir: folder.host_dir, mode: folder.mode } })
      .then((done) => setSaved({ from: held, rows: done.files }))
      .catch((e: unknown) => setTrouble(`Not put back: ${errorText(e)}`));
  };
  if (!given.length) return <span className="text-fg-dim">None</span>;
  /* "CAN'T SEE ANY FOLDER" IS ABOUT THE ROWS DRAWN: a save answers with the new list before the page is read again, so the line goes with the first folder saved,
     not at the next reload. */
  const blind = Boolean(plugin.needs_folder) && !rows.some((r) => r.host_dir);
  /* `pick`: the first place a folder can go opens on its picker, a slot that has room or a path with none. */
  const first = pick ? rows.find((r) => (r.many && (r.max === undefined || rows.filter((x) => x.slot === r.path).length < r.max)) || (!r.many && !r.slot && !r.host_dir)) : undefined;
  return (
    <div role="region" aria-label="Files">
      {blind ? <p className="m-0 mb-3 text-body text-fg">{`${plugin.title} can't see any folder yet. Pick the first one it may use.`}</p> : null}
      <ul className="m-0 list-none p-0">
        {rows.map((folder) => (
          <FolderRow key={folder.path} plugin={plugin.name} title={plugin.title} folder={folder} high={plugin.tier?.in_force === "high"}
            held={rows.filter((r) => r.slot !== undefined && r.slot === folder.path).length}
            onSaved={(next) => setSaved({ from: held, rows: next })} onTakenBack={(taken) => { setTrouble(null); setUndo(taken); }} opened={folder === first} />
        ))}
      </ul>
      <Said text={trouble} bad />
      {undo ? <Toast message={`Took back ${undo.host_dir ?? undo.path}.`} testId="folder-undo-toast" onGone={() => setUndo(null)} action={{ label: "Undo", run: () => putBack(undo) }} /> : null}
      <p className="m-0 mt-2 text-meta text-fg-dimmer"><Shown text={`${plugin.title} uses a change from the next time it starts, not while it is running.`} /></p>
    </div>
  );
}
