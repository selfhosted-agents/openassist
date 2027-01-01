/* The sheet that says a new task in a sentence. The owner types what and when; the console reads it (`POST /schedule/tasks/understand`,
 * which reads the sentence by fixed phrasings and writes nothing) and the sheet shows exactly what a save would store: the schedule as a
 * person says it, what the task does, where its output goes. A sentence that cannot be read says what to say instead, and Save stays
 * off until one can. A saved task is born OFF: creating is not authorising. Save files ONE card (`TASK:create`) that shows the words the sheet shows, and the
 * owner's tap on that card (on Today, in Approvals) switches the task on; the sheet says so before it is pressed.
 * "Remind me to ..." is the one exception: it can be a reminder, which runs no model and is born ON with no card. The sheet says that too, and the owner can
 * make it an AI task instead; where the words alone may not be enough (`plain` is false) the AI task is what it starts as. */
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { useSpaces } from "../../kernel/lib/spaces";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Button } from "../../kernel/ui/kit";
import { Sheet } from "../../kernel/ui/Sheet";
import { Shown } from "../../kernel/ui/Shown";
import { NEW, deliverWords, humanName } from "./words";
import type { Tasks } from "./useTasks";

type Fields = { name: string; task: string; every: string; on: string; at: string; tz: string; said: string; deliver: string[]; kind?: string };
type Reading = { fields: Fields; when: string };
type Understood = Reading & { budget_usd?: number; pre_allows?: string[]; reminder?: Reading & { plain: boolean } };
const LAG_MS = 400;

export function NewTask({ close, tasks }: { close: () => void; tasks: Tasks }) {
  const navigate = useNavigate();
  const spaces = useSpaces();
  const [sentence, setSentence] = useState("");
  const [got, setGot] = useState<Understood | null>(null);
  const [reminds, setReminds] = useState(false);
  const [unclear, setUnclear] = useState<string | null>(null);
  const [reading, setReading] = useState(false);
  const [space, setSpace] = useState("");
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const asked = useRef(0);
  /* A task runs on the owner's clock (Settings › You), and follows it when it moves: `owner` is that zone, read when the task is reckoned. */
  const tz = "owner";

  /* A sentence is read a moment after the last key, and only the newest answer is kept: a slow one must not overwrite a fast one. */
  useEffect(() => {
    const mine = ++asked.current;
    setGot(null);
    setUnclear(null);
    if (!sentence.trim()) { setReading(false); return; }
    setReading(true);
    const timer = setTimeout(() => {
      api<Understood>("/schedule/tasks/understand", { method: "POST", body: { sentence, tz } })
        .then((read) => { if (mine === asked.current) { setGot(read); setReminds(read.reminder?.plain === true); setReading(false); } })
        .catch((e: unknown) => { if (mine === asked.current) { setUnclear(errorText(e)); setReading(false); } });
    }, LAG_MS);
    return () => clearTimeout(timer);
  }, [sentence, tz]);

  const reminder = reminds ? got?.reminder : undefined;
  const saves = reminder ?? got;
  const save = () => {
    if (!saves) return;
    const name = saves.fields.name;
    setBusy(true);
    setSaid(null);
    const made = NEW.made(new Date().toLocaleDateString(undefined, { month: "short", day: "numeric" }));
    api("/schedule/tasks", { method: "POST", body: { ...saves.fields, ...(space ? { space } : {}), made_in: made } })
      .then(() => { tasks.schedule.reload(); tasks.say((reminder ? NEW.savedReminder : NEW.saved)(humanName(name))); close(); navigate(`/tasks/${encodeURIComponent(name)}`); })
      .catch((e: unknown) => setSaid(`${NEW.notSaved}: ${errorText(e)}`))
      .finally(() => setBusy(false));
  };
  const rows: [string, string][] = reminder ? [[NEW.kind, NEW.reminds], [NEW.schedule, reminder.when], [NEW.shows, reminder.fields.task],
    [NEW.delivers, deliverWords({ deliver: reminder.fields.deliver } as never)], [NEW.starts, NEW.startsOn]] : got ? [[NEW.schedule, got.when], [NEW.does, got.fields.task], [NEW.delivers, deliverWords({ deliver: got.fields.deliver } as never)],
    [NEW.budget, NEW.budgetWords(got.budget_usd ?? 0.5)], [NEW.preAllowed, got.pre_allows?.length ? got.pre_allows.join(", ") : NEW.none], [NEW.starts, NEW.startsOff]] : [];
  return (
    <Sheet title={NEW.title} onClose={close} description={NEW.sub} width="w-[min(36rem,calc(100vw-2rem))]">
      <div className="flex flex-col gap-4 p-5">
        <div className="flex flex-col gap-1.5">
          <label htmlFor="new-task" className="text-body font-semibold text-fg-dim">{NEW.label}</label>
          <textarea id="new-task" className="input min-h-24 w-full" rows={3} value={sentence} placeholder={NEW.placeholder} autoFocus
            onChange={(e) => setSentence(e.target.value)} />
          <p role="status" className="m-0 min-h-5 text-body text-fg-dim">{reading ? NEW.reading : unclear ? <Shown text={unclear} /> : ""}</p>
        </div>
        {got ? (
          <section aria-label={NEW.understood} className="rounded-m bg-surface-2 p-4">
            <p className="m-0 mb-2 text-body font-semibold text-fg-dim">{NEW.understood}</p>
            <dl className="m-0 grid grid-cols-[6.5rem_minmax(0,1fr)] gap-x-3 gap-y-1.5 text-body">
              {rows.map(([k, v]) => <div key={k} className="contents"><dt className="text-fg-dimmer">{k}</dt><dd className="m-0 text-fg [overflow-wrap:anywhere]"><Shown text={v} /></dd></div>)}
              {spaces.rows && spaces.rows.length ? (
                <div className="contents">
                  <dt className="text-fg-dimmer"><label htmlFor="new-task-space">{NEW.space}</label></dt>
                  <dd className="m-0"><select id="new-task-space" className="input min-h-11 sm:min-h-0" value={space} onChange={(e) => setSpace(e.target.value)}>
                    <option value="">{NEW.noSpace}</option>
                    {spaces.rows.map((s) => <option key={s.name} value={s.name}>{s.title || s.name}</option>)}
                  </select></dd>
                </div>
              ) : null}
            </dl>
            {got.reminder ? <Button ghost size="xs" onClick={() => setReminds(!reminds)}>{reminds ? NEW.asTask : NEW.asReminder}</Button> : null}
          </section>
        ) : null}
        <Said text={said} bad />
        <div className="flex justify-end gap-2">
          <Button ghost onClick={close}>{NEW.cancel}</Button>
          <Button primary busy={busy} disabled={!got} onClick={save}>{reminder ? NEW.saveReminder : NEW.save}</Button>
        </div>
      </div>
    </Sheet>
  );
}
