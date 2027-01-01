/* The day's cap on endpoints that bill you (`caps.metered_budget_usd_per_day`) beside today's spend: the ledger's own sum over today's window,
 * never a client-side sum. 0 refuses those endpoints, so the bar fills (and goes `stop`) the moment anything is spent against it. THE FIELD SAVES
 * ON CHANGE, as the prototype's does, with no button: a figure is written once it is a whole, valid amount and the owner has paused or left the
 * field, so a figure half typed ("0." on its way to "0.5") is never a cap. */
import { useEffect, useRef, useState } from "react";

import { api } from "../../kernel/lib/api";
import { cost } from "../../kernel/lib/format";
import { useRevision } from "../../kernel/lib/stream";
import { answered, useResource } from "../../kernel/lib/useResource";
import { Said, errorText } from "../../kernel/ui/feedback";
import { ProgressBar } from "../../kernel/ui/kit";
import { sinceMidnight } from "../../kernel/ui/clock";

export const CAP_KEY = "caps.metered_budget_usd_per_day";
const usd = (n: number): string => cost(n, "priced") ?? "";

/** How long the field waits after the last keystroke before it writes the figure. */
const PAUSE_MS = 800;

export function Cap({ value, saved }: { value: number; saved: () => void }) {
  const ledger = useRevision("ledger");
  const today = useResource<{ cost?: number }>(() => api(`/ledger?days=${sinceMidnight(Date.now())}`), [ledger]);
  const [draft, setDraft] = useState<string | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  /* THE FIGURE BEING WRITTEN: a raise asks for the password, the sheet takes the focus, and the field's blur wrote the same figure again, so one change
     asked twice. A figure already on its way is not sent again. */
  const sending = useRef<string | null>(null);
  const shown = draft ?? String(value);
  const typed = Number(shown);
  const valid = shown.trim() !== "" && Number.isFinite(typed) && typed >= 0;
  const spent = answered(today)?.cost ?? 0;
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);
  /* Write `text` as the cap when it is a valid amount other than the one held; the draft is dropped only if the owner has not typed on since. */
  const write = (text: string) => {
    if (timer.current) clearTimeout(timer.current);
    const amount = Number(text);
    if (text.trim() === "" || !Number.isFinite(amount) || amount < 0 || amount === value || sending.current === text) return;
    sending.current = text;
    api("/settings", { method: "PUT", body: { values: { [CAP_KEY]: amount } } })
      .then(() => { setDraft((now) => (now === text ? null : now)); setSaid(null); saved(); })
      .catch((e: unknown) => setSaid(errorText(e)))
      .finally(() => { if (sending.current === text) sending.current = null; });
  };
  return (
    <section className="card card-pad section" aria-label="Daily cap">
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-2">
        <b className="text-ui font-semibold text-fg">Daily cap</b>
        <span className="text-body text-fg-dimmer">Turns stop and ask once it's reached</span>
        <span className="ml-auto flex items-center gap-1.5">
          <label className="sr-only" htmlFor="daily-cap">Daily cap in dollars</label>
          <span className="text-fg-dim">$</span>
          <input id="daily-cap" className="input h-8 w-20 tnum" inputMode="decimal" value={shown} aria-invalid={!valid || undefined}
            title="writes the cap when you stop typing; 0 refuses every endpoint that bills you"
            onChange={(e) => {
              const text = e.target.value;
              setDraft(text);
              if (timer.current) clearTimeout(timer.current);
              timer.current = setTimeout(() => write(text), PAUSE_MS);
            }}
            onBlur={() => { if (draft !== null) write(draft); }}
            onKeyDown={(e) => { if (e.key === "Enter" && draft !== null) write(draft); }} />
        </span>
      </div>
      {/* hostd holds its own cap, from its environment (`hostd/spend.py`), and the lower of the two stops a call. */}
      <p className="m-0 mt-1 text-body text-fg-dimmer">It can lower the vault's own daily cap, never raise it.</p>
      {today.error ? <Said text={`today's spend did not load: ${today.error}`} bad /> : (
        <div className="mt-3">
          <ProgressBar label={`${usd(spent)} spent today against a cap of ${usd(value)}`} tone={value <= spent ? "stop" : "neutral"}
            fraction={value > 0 ? spent / value : spent > 0 ? 1 : 0} />
        </div>
      )}
      <Said text={said} bad />
    </section>
  );
}
