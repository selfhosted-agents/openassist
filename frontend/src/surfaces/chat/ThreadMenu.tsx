/* THE THREAD MENU, the sheet the head's ⋯ opens: what can be done to this one conversation. Pin it, put it in a folder or a space,
 * fork it at its last answer, track it as a goal or finish the goal it is, rename it, delete it. Each is a real route (`PATCH /sessions/{id}`, `POST /sessions/{id}/fork`,
 * `DELETE /sessions/{id}`); a verb with nothing to act on is not drawn (no Fork before there is an answer, no folder to move to
 * until one is made here).
 *
 * LAZY: it is reached from the head's button, so it stays out of the first paint (`Sheet`'s own rule).
 *
 * A FORK STARTS UNDER THE PARENT'S POSTURE and takes no grant (`POST /sessions/{id}/fork`); when the sentinel does not confirm, no
 * fork is made and the sentence below says so. A chat uses its space's plugins without a card, and another space's asks first (`core/agent/spacehold.py`).
 */
import { useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { say } from "../../kernel/lib/said";
import { useSpaces } from "../../kernel/lib/spaces";
import { useResource } from "../../kernel/lib/useResource";
import { Icon, type IconName } from "../../kernel/ui/Icon";
import { Sheet } from "../../kernel/ui/Sheet";
import type { SessionRow } from "../../kernel/lib/turntypes";

import type { Folder } from "./ChatFolders";
import { chatName } from "../../kernel/lib/chatName";
import { STARTED_CLEAN, startClean } from "../../kernel/lib/startClean";

export type Thread = {
  id: string; title: string; pinned: boolean; space: string | null; folder: number | null;
  /** The id of the answer a fork would end at, when there is one. */
  forkAt: number | null;
  /** The open goal this conversation works toward (Today's strip), or null. */
  goal?: { id: string; title: string } | null;
};

export type Step = "menu" | "folder" | "space" | "delete";

function Row({ icon, label, onClick, danger = false, hint }: { icon: IconName; label: string; onClick: () => void; danger?: boolean; hint?: string }) {
  return (
    <button type="button" onClick={onClick}
      className={`flex w-full cursor-pointer items-center gap-3 border-0 border-t border-line bg-transparent px-3.5 py-3 pointer-coarse:min-h-11
                  text-left text-ui first:border-t-0 hover:bg-surface-2 ${danger ? "text-stop" : "text-fg"}`}>
      <Icon name={icon} size={16} />
      <span className="min-w-0 flex-1 font-[550]">{label}</span>
      {hint ? <span className="shrink-0 text-meta text-fg-dimmer">{" "}{hint}</span> : null}
    </button>
  );
}

const Frame = ({ children }: { children: ReactNode }) => (
  <div className="overflow-hidden rounded-m border border-line">{children}</div>
);

export default function ThreadMenu({ thread, onClose, onChanged, onRename, start = "menu" }: {
  thread: Thread; onClose: () => void;
  /** The step it opens on: the head's "Add to a space" opens the list of spaces. */
  start?: Step;
  /** Something about this conversation changed (pinned, filed): the head reads it again. */
  onChanged: () => void;
  onRename: () => void;
}) {
  const [step, setStep] = useState<Step>(start);
  const [said, setSaid] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const navigate = useNavigate();
  const spaces = useSpaces();
  const folders = useResource<Folder[]>(() => api<Folder[]>("/chat-folders"), []);

  const go = (work: Promise<unknown>, then: () => void, what: string) => {
    setBusy(true);
    setSaid(null);
    work.then(then).catch((error: unknown) => setSaid(`${what}: ${error instanceof Error ? error.message : String(error)}`))
      .finally(() => setBusy(false));
  };
  const patch = (body: Record<string, unknown>, what: string) =>
    go(api(`/sessions/${encodeURIComponent(thread.id)}`, { method: "PATCH", body }), () => { onChanged(); onClose(); }, what);
  const file = (id: number | null) => patch({ folder_id: id }, "It was not moved");
  const makeFolder = () => {
    const said = name.trim();
    if (!said) return;
    go(api<Folder>("/chat-folders", { method: "POST", body: { name: said } })
      .then((made) => api(`/sessions/${encodeURIComponent(thread.id)}`, { method: "PATCH", body: { folder_id: made.id } })),
    () => { onChanged(); onClose(); }, "The folder was not made");
  };
  const fork = () => {
    setBusy(true);
    setSaid(null);
    api<SessionRow>(`/sessions/${encodeURIComponent(thread.id)}/fork`, { method: "POST", body: { message_id: thread.forkAt } })
      .then((made) => { onClose(); navigate(`/chat/${made.id}`); })
      .catch((error: unknown) => setSaid(`It was not forked: ${error instanceof Error ? error.message : String(error)}`))
      .finally(() => setBusy(false));
  };
  /* A GOAL IS THE OWNER'S: made here from this conversation, finished or let go here, and shown on Today's strip. Nothing else makes one. */
  const [told, setTold] = useState<string | null>(null);
  const track = () => go(api("/goals", { method: "POST", body: { title: chatName(thread.title), session_id: thread.id } }),
    () => { onChanged(); setTold("It is a goal now, on Today."); }, "It was not made a goal");
  const finish = (how: "done" | "dropped") => go(api(`/goals/${encodeURIComponent(thread.goal?.id ?? "")}/finish`, { method: "POST", body: { how } }),
    () => { onChanged(); setTold(how === "done" ? "Marked done. It is off Today." : "Dropped. It is off Today."); }, "The goal was not changed");
  /* START CLEAN: the sentinel forgets what this conversation read from outside, and the model's next turn begins after its last message. The transcript stays, with a line where it was dropped. */
  const cleanStart = () => go(startClean(thread.id),
    () => { onChanged(); setTold(STARTED_CLEAN); }, "It was not started clean");
  const remove = () => go(api(`/sessions/${encodeURIComponent(thread.id)}`, { method: "DELETE" }),
    () => { say("Chat deleted."); onClose(); navigate("/chat"); }, "It was not deleted");

  const back = (
    <button type="button" onClick={() => { setStep("menu"); setSaid(null); }}
      className="mb-2 inline-flex cursor-pointer items-center gap-1.5 border-0 bg-transparent p-0 text-meta font-[550] text-fg-dimmer hover:text-fg">
      <Icon name="back" size={14} />Back
    </button>
  );
  const title = step === "folder" ? "Move to folder" : step === "space" ? "Move to space" : chatName(thread.title);
  return (
    <Sheet title={title} onClose={onClose} place="center" width="w-[min(26rem,92vw)]"
      description="What can be done to this conversation.">
      <div className="px-4 pb-4 pt-1" aria-busy={busy || undefined}>
        {step === "menu" ? (
          <Frame>
            <Row icon="pin" label={thread.pinned ? "Unpin" : "Pin"} onClick={() => patch({ pinned: !thread.pinned }, "It was not pinned")} />
            <Row icon="folder" label="Move to folder" onClick={() => setStep("folder")} />
            <Row icon="spaces" label={thread.space ? "Move to space" : "Add to a space"} onClick={() => setStep("space")} />
            {thread.forkAt != null ? <Row icon="fork" label="Fork" hint="from the last answer" onClick={fork} /> : null}
            {thread.goal ? (
              <>
                <Row icon="check" label="Mark the goal done" hint={thread.goal.title} onClick={() => finish("done")} />
                <Row icon="close" label="Drop the goal" onClick={() => finish("dropped")} />
              </>
            ) : <Row icon="target" label="Track as a goal" hint="on Today" onClick={track} />}
            <Row icon="pen" label="Rename" onClick={() => { onClose(); onRename(); }} />
            <Row icon="refresh" label="Start clean" hint="drops what it read" onClick={cleanStart} />
            <Row icon="trash" label="Delete" danger onClick={() => setStep("delete")} />
          </Frame>
        ) : null}
        {step === "folder" ? (
          <>
            {back}
            <Frame>
              {thread.folder != null ? <Row icon="close" label="No folder" onClick={() => file(null)} /> : null}
              {(folders.data ?? []).filter((f) => f.id !== thread.folder).map((f) => (
                <Row key={f.id} icon="folder" label={f.name} hint={String(f.conversations)} onClick={() => file(f.id)} />
              ))}
              <div className="flex items-center gap-2 border-t border-line px-3.5 py-2.5 first:border-t-0">
                <input value={name} aria-label="a new folder's name" placeholder="New folder" maxLength={60}
                  onChange={(event) => setName(event.target.value)}
                  onKeyDown={(event) => { if (event.key === "Enter" && !event.nativeEvent.isComposing) makeFolder(); }}
                  className="h-8 pointer-coarse:h-11 min-w-0 flex-1 rounded-in border border-line-hi bg-surface px-2 text-ui text-fg" />
                <button type="button" onClick={makeFolder} disabled={!name.trim()}
                  className="inline-flex h-8 pointer-coarse:h-11 cursor-pointer items-center rounded-in border border-line-hi bg-surface px-3 text-ui font-[550] text-fg
                             disabled:cursor-default disabled:opacity-50">
                  Make and move
                </button>
              </div>
            </Frame>
          </>
        ) : null}
        {step === "space" ? (
          <>
            {back}
            {spaces.error ? <p role="alert" className="m-0 mb-2 text-meta text-stop">The spaces could not be read.</p> : null}
            <Frame>
              {thread.space ? <Row icon="close" label="No space" onClick={() => patch({ space: null }, "It was not moved")} /> : null}
              {(spaces.rows ?? []).filter((space) => space.name !== thread.space).map((space) => (
                <Row key={space.name} icon="spaces" label={space.title} onClick={() => patch({ space: space.name }, "It was not moved")} />
              ))}
              {!spaces.error && spaces.rows && !spaces.rows.length && !thread.space ? (
                <p className="m-0 px-3.5 py-3 text-ui text-fg-dimmer">No space is installed yet. Make one from Spaces.</p>
              ) : null}
            </Frame>
            <p className="m-0 mt-2 text-meta text-fg-dimmer">A chat uses its space's connectors without asking; another space's connector asks first.</p>
          </>
        ) : null}
        {step === "delete" ? (
          <>
            {back}
            <p className="m-0 mb-3 text-ui text-fg">Delete “{chatName(thread.title)}”? Its turns go; what it cost stays in Activity.</p>
            <button type="button" onClick={remove} disabled={busy}
              className="inline-flex h-8 pointer-coarse:h-11 cursor-pointer items-center rounded-in border border-stop bg-stop-soft px-3 text-ui font-[550] text-stop disabled:opacity-50">
              Delete
            </button>
          </>
        ) : null}
        {told && !said ? <p role="status" className="m-0 mt-3 text-meta text-fg-dim">{told}</p> : null}
        {said ? <p role="alert" className="m-0 mt-3 text-meta text-stop">{said}</p> : null}
      </div>
    </Sheet>
  );
}
