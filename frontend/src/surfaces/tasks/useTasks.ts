/* The Tasks screen's one set of reads and acts, so the list and a task's page cannot disagree:
 * the schedule (read again when the stream says it moved), the toast, and the presses: Run now,
 * the switch and Delete.
 *
 * A press on Run now is guarded twice. A run of that task that `GET /schedule` still lists as
 * queued or running refuses a second press here, and so does a press already on its way (a ref,
 * so two clicks in one frame are one). The route refuses it too, with a 409; this keeps the
 * screen from asking.
 */
import { useCallback, useRef, useState, type MutableRefObject } from "react";

import { api } from "../../kernel/lib/api";
import { taskTitle } from "../../kernel/lib/morning";
import { say } from "../../kernel/lib/said";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import type { Resource } from "../../kernel/lib/useResource";
import { errorText, failedAs } from "../../kernel/ui/feedback";
import type { Ledger, LedgerTask } from "../../contract/wire";
import { LIVE, liveRun, TASKS, type Job, type Schedule } from "./words";

export type Tasks = {
  schedule: Resource<Schedule>;
  /** What a task spent, from `GET /ledger`'s `by_task`, the figure Usage > By task draws. */
  spent: (name: string) => LedgerTask | undefined;
  /** Whether `spent` can be trusted: a ledger still loading or failed says nothing about "no runs". */
  ledger: "ok" | "loading" | "error";
  toast: string | null;
  clearToast: () => void;
  failed: string | null;
  /** The task whose page was last open: the list puts focus on its row when the owner comes back, so Back lands where they left. */
  opened: MutableRefObject<string | null>;
  /** Whether a run of this task is going or about to: its button is busy and starts nothing. */
  busy: (name: string) => boolean;
  /** Whether a press of Run now is still on its way: no run has been made for it yet, and the route may refuse it. */
  starting: (name: string) => boolean;
  run: (job: Job) => void;
  /** Switch a task on or off; the schedule is read again. Switching on names the most one run may spend when the screen shows an amount: that
   *  is what the owner agrees to with the tap. Resolves to whether the route took it. */
  enable: (name: string, next: boolean, budget?: number) => Promise<boolean>;
  /** Change what one run of a task that is on may spend, which agrees to the new amount. Resolves to whether the route took it. */
  setBudget: (name: string, usd: number) => Promise<boolean>;
  /** Pin a task the owner wrote to a model, or back to the chat chain with `""`; the schedule is read again. A cloud model also lets the task use models that bill
   *  you (`core/api/v1/owner.py`), so the page's "Cloud models" row follows. Resolves to whether the route took it. */
  setModel: (name: string, model: string) => Promise<boolean>;
  /** Delete a task the owner wrote; the schedule is read again. */
  remove: (name: string) => Promise<boolean>;
  say: (words: string) => void;
};

/** The zone Settings holds (`assistant.tz`), which a task on `owner` follows: named where a schedule is shown or changed. Empty until it is read. */
export function useOwnerZone(): string {
  const levers = useResource<{ settings?: { key: string; value?: unknown }[] }>(() => api("/settings"), []);
  return String(levers.data?.settings?.find((s) => s.key === "assistant.tz")?.value ?? "");
}

export function useTasks(): Tasks {
  const revision = useRevision("schedule");
  const schedule = useResource<Schedule>(() => api<Schedule>("/schedule"), [revision]);
  const ledger = useResource<Ledger>(() => api<Ledger>("/ledger"), [revision]);
  const spent = useCallback(
    (name: string) => ledger.data?.by_task?.find((t) => t.name === name), [ledger.data]);
  const ledgerState = ledger.data ? "ok" : ledger.error ? "error" : "loading";
  const opened = useRef<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  /* Each task's press, by name: on its way (no occurrence yet) or answered with the occurrence
     the route made, which counts until the history lists it finished. */
  const pressed = useRef(new Map<string, number | null>());
  const [, bump] = useState(0);
  const history = schedule.data?.history;

  /* A task is named to the owner by its title, in what a press says of it; the key is for the routes. */
  const titled = useCallback((name: string) => schedule.data?.jobs.find((j) => j.name === name)?.title ?? taskTitle(name), [schedule.data]);
  const busy = useCallback((name: string) => {
    if (liveRun(history, name)) return true;
    if (!pressed.current.has(name)) return false;
    const id = pressed.current.get(name);
    if (id == null) return true;
    const row = history?.find((o) => o.id === id);
    /* Not listed yet is still going, unless the list already holds a newer row: it was read
       after this one was made, so a run missing from it has left the page. */
    return row ? LIVE.has(String(row.status)) : !history?.some((o) => o.id > id);
  }, [history]);

  const starting = useCallback((name: string) => pressed.current.get(name) === null, []);

  const run = useCallback((job: Job) => {
    if (busy(job.name)) return;
    pressed.current.set(job.name, null);
    bump((n) => n + 1);
    setFailed(null);
    api<{ occurrence?: number }>(`/schedule/jobs/${encodeURIComponent(job.name)}/run`,
                                  { method: "POST" })
      .then((made) => {
        if (made.occurrence == null) pressed.current.delete(job.name);
        else pressed.current.set(job.name, made.occurrence);
        setToast(TASKS.runStarted(titled(job.name)));
        schedule.reload();
      })
      .catch((caught: unknown) => {
        pressed.current.delete(job.name);
        setFailed(`${titled(job.name)} did not start — ${errorText(caught)}`);
      })
      .finally(() => bump((n) => n + 1));
  }, [busy, schedule, titled]);

  const reread = schedule.reload;
  const enable = useCallback((name: string, next: boolean, budget?: number) => {
    setFailed(null);
    return api(`/schedule/jobs/${encodeURIComponent(name)}/enabled`,
               { method: "PUT", body: { enabled: next, ...(next && budget !== undefined ? { budget_usd: budget } : {}) } })
      .then(() => { reread(); return true; })
      .catch((caught: unknown) => {
        setFailed(failedAs(`${titled(name)} was not switched ${next ? "on" : "off"}`, caught));
        return false;
      });
  }, [reread, titled]);

  const setBudget = useCallback((name: string, usd: number) => {
    setFailed(null);
    return api(`/schedule/jobs/${encodeURIComponent(name)}/enabled`, { method: "PUT", body: { enabled: true, budget_usd: usd } })
      .then(() => { reread(); return true; })
      .catch((caught: unknown) => { setFailed(failedAs(`${titled(name)}'s budget was not changed`, caught)); return false; });
  }, [reread, titled]);

  const setModel = useCallback((name: string, model: string) => {
    setFailed(null);
    return api(`/schedule/tasks/${encodeURIComponent(name)}/model`, { method: "PUT", body: { model } })
      .then(() => { reread(); return true; })
      .catch((caught: unknown) => { setFailed(failedAs(`${titled(name)}'s model was not changed`, caught)); return false; });
  }, [reread, titled]);

  const remove = useCallback((name: string) => {
    setFailed(null);
    return api(`/schedule/tasks/${encodeURIComponent(name)}`, { method: "DELETE" })
      .then(() => { say("Task deleted."); schedule.reload(); return true; })
      .catch((caught: unknown) => { setFailed(failedAs(`${titled(name)} was not deleted`, caught)); return false; });
  }, [schedule, titled]);

  return { schedule, toast, clearToast: useCallback(() => setToast(null), []), failed, opened,
           spent, ledger: ledgerState, busy, starting, run, enable, setBudget, setModel, remove, say: setToast };
}
