/* Files: the folder a plugin is given for each path it declared. Any path on this machine, typed, or picked from the browse sheet beside the field
 * (`FolderSheet`), which lists the folders a plugin may be given: a browser cannot read a path off a file dialog. The mode is read-only unless the
 * plugin declared read-write and the owner widens it, and a high-tier plugin is given its folders read-only whatever it declared; the console
 * refuses a wider one, and the broker checks the folder itself at every start (`docs/specs/plugins.md`). */
import { lazy, Suspense, useState } from "react";

import type { PluginCard } from "../../contract/wire";
import { Field } from "../../kernel/ui/Field";
import { Button } from "../../kernel/ui/kit";
import { Seg } from "../../kernel/ui/Seg";
import { Shown } from "../../kernel/ui/Shown";
import { ACCESS, titleOf } from "./words";

const FolderSheet = lazy(() => import("./FolderSheet"));

/** The Browse button of a folder field and the sheet it opens. A path typed beforehand is where the sheet opens, and the pick fills the field. */
export function Browse({ who, label, from, onPick }: { who: string; label: string; from: string; onPick: (path: string) => void }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button size="xs" label={label} onClick={() => setOpen(true)}>Browse…</Button>
      {open ? (
        <Suspense fallback={null}>
          <FolderSheet who={who} from={from.startsWith("/") ? from.trim() : ""} onClose={() => setOpen(false)}
            onPick={(path) => { setOpen(false); onPick(path); }} />
        </Suspense>
      ) : null}
    </>
  );
}

export type Pick = { dir: string; mode: string };
export type Picks = Record<string, Pick>;
/** A folder as the settings route answered it. */
export type Saved = { path: string; mode: string; host_dir: string | null };

export const emptyPicks = (card: PluginCard): Picks => Object.fromEntries(card.files.map((f) => [f.path, { dir: "", mode: "ro" }]));
export const named = (picks: Picks) => Object.values(picks).every((p) => p.dir.trim() !== "");

export function FolderInput({ files, picks, onPick, readOnly, plugin }: {
  files: PluginCard["files"]; picks: Picks; onPick: (path: string, pick: Pick) => void; readOnly: boolean; plugin: string;
}) {
  return (
    <div className="flex flex-col gap-3">
      {files.map((file) => {
        const pick = picks[file.path] ?? { dir: "", mode: "ro" };
        return (
          <div key={file.path} className="flex flex-wrap items-end gap-3">
            <Field label={`Folder for ${file.path}`} mono className="min-w-[16rem] flex-1" value={pick.dir}
              placeholder="the full path on this machine" hint={`The connector sees it as ${file.path}.`}
              onChange={(e) => onPick(file.path, { ...pick, dir: e.target.value })} />
            <span className="pb-1"><Browse who={titleOf(plugin)} label={`Browse for ${file.path}`} from={pick.dir}
              onPick={(dir) => onPick(file.path, { ...pick, dir })} /></span>
            {file.mode === "rw" && !readOnly ? (
              <Seg label={`Access to ${file.path}`} value={pick.mode} onChange={(mode) => onPick(file.path, { ...pick, mode })}
                options={[{ key: "ro", label: ACCESS.ro }, { key: "rw", label: ACCESS.rw }]} />
            ) : <span className="pb-2 text-meta text-fg-dim">{ACCESS.ro}</span>}
          </div>
        );
      })}
    </div>
  );
}

/** What was saved, one line a folder: `/home/example/Documents → /data · read-only`. */
export function SavedFolders({ rows }: { rows: Saved[] }) {
  return (
    <ul aria-label="folders" className="m-0 list-none p-0 font-mono text-meta text-fg break-all">
      {rows.map((r) => <li key={r.path}><Shown text={`${r.host_dir ?? ""} → ${r.path} · ${ACCESS[r.mode] ?? r.mode}`} /></li>)}
    </ul>
  );
}
