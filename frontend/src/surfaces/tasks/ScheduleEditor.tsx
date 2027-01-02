/* A task's schedule, changed on its page: every day, weekdays, one day a week or once on a date, at a time, in the owner's zone or the one the task keeps;
 * or every N minutes or hours on a fixed grid, which has no time of day or zone. `PUT /schedule/jobs/{name}` takes exactly `every` (`day`, `weekday`,
 * `week`, `once`, `interval`), `on` (an interval's period in whole minutes), `at` (HH:MM) and `tz`, and checks them with the same rules the scheduler loads
 * by (`core/api/v1/owner.py`); its refusal is shown as it says it. Every kind the route takes is offered, and Save with nothing changed sends the schedule
 * back as it was (a one-off stays a one-off, an interval an interval). `tz: "owner"` is the zone set in Settings › You, read each time the task is reckoned.
 * The next run is the route's own (`next_ms` of `GET /schedule`), said on the task's own clock. */
import { useEffect, useRef, useState } from "react";

import { api } from "../../kernel/lib/api";
import { Button } from "../../kernel/ui/kit";
import { Said, notSaved } from "../../kernel/ui/feedback";
import { whenWords, type Job } from "./words";

const HOW = [
  { key: "day", label: "Every day" },
  { key: "weekday", label: "Weekdays (Monday to Friday)" },
  { key: "week", label: "Once a week" },
  { key: "once", label: "Once, on a date" },
  { key: "interval", label: "Every few minutes or hours" },
] as const;
/** The shortest period an interval may have (`MIN_INTERVAL_MIN` in `core/jobs/scheduler/job.py`). */
const MIN_INTERVAL_MIN = 5;
const DAYS = [["mon", "Monday"], ["tue", "Tuesday"], ["wed", "Wednesday"], ["thu", "Thursday"], ["fri", "Friday"], ["sat", "Saturday"], ["sun", "Sunday"]] as const;
const OWNER = "owner";

export const SCHEDULE = {
  title: "Schedule", next: "Next run", change: "Change", changeLabel: "Change when this task runs", save: "Save", cancel: "Cancel",
  help: "When this task runs. Times are in the zone shown.",
  how: "How often", day: "Day", date: "Date", time: "Time", zone: "Time zone", every: "Every", unit: "Unit", minutes: "minutes", hours: "hours",
  tooOften: `A task runs at most every ${MIN_INTERVAL_MIN} minutes, in whole minutes or hours.`,
  yours: (zone: string) => `Your time zone${zone ? ` (${zone})` : ""}`,
  saved: "Saved. The new schedule is in force.", failed: (why: unknown) => notSaved(why),
  noNext: "Not scheduled: it is switched off or has no run ahead.",
} as const;

/** `n` and `unit` are an interval's period as typed ("2" hours); `on` carries it in minutes only once saved. */
type Draft = { every: string; on: string; at: string; tz: string; n: string; unit: "minutes" | "hours" };

/** The task's schedule as it stands, every field kept: Save with nothing changed sends back exactly this. A whole number of hours reads as hours. */
const draftOf = (job: Job): Draft => {
  const minutes = job.every === "interval" ? Number(job.on) : 60;
  const hours = minutes % 60 === 0;
  return { every: job.every || "day", on: job.on || "mon", at: job.at || "07:00", tz: job.tz || OWNER, n: String(hours ? minutes / 60 : minutes), unit: hours ? "hours" : "minutes" };
};
/** The period in whole minutes, or null under the floor or not a whole number. */
const periodOf = (d: Draft): number | null => {
  const minutes = /^\d+$/.test(d.n.trim()) ? Number(d.n) * (d.unit === "hours" ? 60 : 1) : 0;
  return minutes >= MIN_INTERVAL_MIN ? minutes : null;
};
const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;

/** "Mon Jan 5, 07:00" on the task's own clock (the zone the row above names), not this browser's. */
export function nextWords(ms: number, zone: string): string {
  try {
    return new Intl.DateTimeFormat(undefined, { weekday: "short", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", ...(zone ? { timeZone: zone } : {}) }).format(ms);
  } catch { return new Date(ms).toLocaleString(); }
}

/** Today's date in `zone`, `YYYY-MM-DD` (the form `en-CA` writes), or this browser's where the zone is not known. */
function todayIn(zone: string): string {
  const day = (timeZone?: string) => new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit", timeZone }).format(new Date());
  try { return day(zone || undefined); } catch { return day(); }
}

/** The form that changes a schedule, and its save: shown under the row's schedule on a task's page and under its chip in the list. It starts from the schedule as it stands and
 *  takes focus on its time field (or its first, for an interval, which has none); `onSaved` runs once the route has taken the change, and a refusal stays here as it says it. */
export function ScheduleForm({ job, ownerZone, onSaved, onCancel }: { job: Job; ownerZone: string; onSaved: () => void; onCancel: () => void }) {
  const [draft, setDraft] = useState<Draft>(() => draftOf(job));
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const formRef = useRef<HTMLFormElement>(null);
  useEffect(() => { (formRef.current?.querySelector<HTMLElement>("input[type=time]") ?? formRef.current?.querySelector<HTMLElement>("select, input"))?.focus(); }, []);
  const save = () => {
    const period = draft.every === "interval" ? periodOf(draft) : undefined;
    if (period === null) { setSaid(SCHEDULE.tooOften); return; }
    setBusy(true);
    setSaid(null);
    const body = { every: draft.every, on: period === undefined ? draft.on : String(period), at: draft.at, tz: draft.tz };
    api(`/schedule/jobs/${encodeURIComponent(job.name)}`, { method: "PUT", body })
      .then(onSaved)
      .catch((e: unknown) => { setSaid(SCHEDULE.failed(e)); setBusy(false); });
  };
  /* Moving between a weekday and a date, `on` changes kind with it: a week starts on Monday, a one-off on the date it had or today. */
  const set = (key: keyof Draft) => (e: { target: { value: string } }) => setDraft((d) => {
    const next = { ...d, [key]: e.target.value };
    if (key === "every" && /^\d+$/.test(next.on)) next.on = "mon";
    if (key === "every" && next.every === "week" && !DAYS.some(([day]) => day === next.on)) next.on = "mon";
    if (key === "every" && next.every === "once" && !ISO_DAY.test(next.on)) next.on = ISO_DAY.test(job.on ?? "") ? job.on! : todayIn(next.tz === OWNER ? ownerZone : next.tz);
    return next;
  });
  const field = "input min-h-11 w-auto sm:min-h-0";
  return (
    <>
      <form ref={formRef} className="flex flex-wrap items-end gap-3" aria-label={SCHEDULE.changeLabel} onSubmit={(e) => { e.preventDefault(); save(); }}>
        <label className="grid gap-1 text-meta text-fg-dim">{SCHEDULE.how}
          <select className={field} value={draft.every} onChange={set("every")}>
            {HOW.map((h) => <option key={h.key} value={h.key}>{h.label}</option>)}
          </select>
        </label>
        {draft.every === "interval" ? (
          <>
            <label className="grid gap-1 text-meta text-fg-dim">{SCHEDULE.every}
              <input type="number" required min={1} step={1} inputMode="numeric" className={`${field} w-20`} value={draft.n} onChange={set("n")} />
            </label>
            <label className="grid gap-1 text-meta text-fg-dim">{SCHEDULE.unit}
              <select className={field} value={draft.unit} onChange={set("unit")}>
                <option value="minutes">{SCHEDULE.minutes}</option>
                <option value="hours">{SCHEDULE.hours}</option>
              </select>
            </label>
          </>
        ) : null}
        {draft.every === "once" ? (
          <label className="grid gap-1 text-meta text-fg-dim">{SCHEDULE.date}
            <input type="date" required className={field} value={draft.on} onChange={set("on")} />
          </label>
        ) : null}
        {draft.every === "week" ? (
          <label className="grid gap-1 text-meta text-fg-dim">{SCHEDULE.day}
            <select className={field} value={draft.on} onChange={set("on")}>
              {DAYS.map(([key, name]) => <option key={key} value={key}>{name}</option>)}
            </select>
          </label>
        ) : null}
        {draft.every === "interval" ? null : (
          <>
            <label className="grid gap-1 text-meta text-fg-dim">{SCHEDULE.time}
              <input type="time" required className={field} value={draft.at} onChange={set("at")} />
            </label>
            <label className="grid gap-1 text-meta text-fg-dim">{SCHEDULE.zone}
              <select className={field} value={draft.tz} onChange={set("tz")}>
                <option value={OWNER}>{SCHEDULE.yours(ownerZone)}</option>
                {job.tz && job.tz !== OWNER ? <option value={job.tz}>{job.tz}</option> : null}
              </select>
            </label>
          </>
        )}
        <span className="flex gap-2">
          <Button primary type="submit" busy={busy}>{SCHEDULE.save}</Button>
          <Button ghost onClick={onCancel}>{SCHEDULE.cancel}</Button>
        </span>
      </form>
      <Said text={said} bad plain />
    </>
  );
}

/** The rows of the "How it runs" card: the schedule (with Change) and the next run. `ownerZone` is the zone Settings holds, to name `owner`. */
export function ScheduleRows({ job, ownerZone, reread, Row }: {
  job: Job; ownerZone: string; reread: () => void;
  Row: (props: { label: string; hint?: string; children: React.ReactNode }) => React.ReactElement;
}) {
  const [editing, setEditing] = useState(false);
  const [saved, setSaved] = useState(false);
  const zoneWords = (tz?: string) => (!tz || tz === OWNER ? SCHEDULE.yours(ownerZone) : tz);
  const shownZone = !job.tz || job.tz === OWNER ? ownerZone : job.tz;
  return (
    <>
      <div data-spec="task.schedule" className="border-t border-line px-4 py-3 first:border-t-0">
        <div className="flex items-center gap-3">
          <div className="min-w-0 flex-1">
            <div className="text-ui text-fg">{SCHEDULE.title}</div>
            <div className="text-body text-fg-dim">{SCHEDULE.help}</div>
          </div>
          {editing ? null : (
            <span className="inline-flex max-w-[55%] shrink-0 items-center justify-end gap-2 text-right text-body text-fg-dim">
              <span className="[overflow-wrap:anywhere]">{job.every === "interval" ? whenWords(job) : `${whenWords(job)} · ${zoneWords(job.tz)}`}</span>
              <Button ghost size="xs" label={SCHEDULE.changeLabel} onClick={() => { setSaved(false); setEditing(true); }}>{SCHEDULE.change}</Button>
            </span>
          )}
        </div>
        {editing ? (
          <div className="mt-3">
            <ScheduleForm job={job} ownerZone={ownerZone} onCancel={() => setEditing(false)} onSaved={() => { setEditing(false); setSaved(true); reread(); }} />
          </div>
        ) : null}
        <Said text={saved ? SCHEDULE.saved : null} plain />
      </div>
      <Row label={SCHEDULE.next}>{job.next_ms ? nextWords(job.next_ms, shownZone) : SCHEDULE.noNext}</Row>
    </>
  );
}
