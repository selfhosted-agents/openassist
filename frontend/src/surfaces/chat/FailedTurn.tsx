/* A TURN THAT FAILED, drawn as the system's note and never as the assistant's words: one plain sentence, a Retry beside it, and
 * whatever else the turn kept (the chain's account, what ran, what the tools returned, why it failed) behind Why: its own word,
 * since Details is the answer bar's, which opens the trace. The sentence is the first paragraph of the turn's text
 * (`core/runs/record.exhausted_ending`), the rest follows it, and a reloaded turn has all of it.
 *
 * RETRY WAITS OUT THE MODEL'S COOLDOWN. While the model is busy the button counts down and is off, then opens: it sends the
 * same question again, so there is no timer here that sends for the owner and nothing to cancel.
 *
 * A REFUSAL IS DRAWN IN `--stop` AND OFFERS WAY OUT, when the server can say what it was (`Refusal`, `core/runs/refusal.py`). Tools that fill the
 * model's window are the one: the sentence names the plugin, the line under it gives the numbers, and the buttons are the owner's two ways out,
 * that plugin's page and the model picker, with Retry for after. The facts are the server's (the plugin slug is validated there); the words
 * are the server's template, so the page reads no sentence for them.
 *
 * THE VAULT'S PROXY REFUSED THE MODEL'S ENDPOINT (`proxy_refused`): the turn's own sentence stays "could not be reached" (the model reads it on the next turn), and the
 * server's `says`, which names the host and the fix, is drawn under it for the owner alone.
 *
 * TWO WAYS OUT ARE ONE TAP AND STAY ON THIS MACHINE. "Send without <plugin>'s tools" asks the same question again with that plugin's tools
 * left out, for this turn only, and changes no setting. "Turn off <plugin>'s write and send tools" switches those two groups Off (the plugin page's own
 * group switch, with an Undo) and asks again; it is offered only while some write or send tool is on.
 */
import { useState } from "react";
import { Link } from "react-router-dom";

import { titleOf } from "../../kernel/lib/pluginName";
import { useWriteSendOff } from "../../kernel/lib/writeSendOff";
import { Icon } from "../../kernel/ui/Icon";
import { Markdown } from "../../kernel/ui/Markdown";
import type { Refusal } from "../../contract/wire";

import { useSecondsUntil, waitWords } from "./countdown";
import { ASK_AGAIN, DENIED, KEPT } from "./failed";
import { usePickAnotherModel } from "./pickAnother";
import { useSayWithUndo } from "./sayWithUndo";

const BUTTON = `inline-flex h-7 pointer-coarse:h-11 cursor-pointer items-center gap-1.5 rounded-in border border-line-hi bg-surface px-2.5
                text-body font-[550] text-fg no-underline tnum hover:enabled:bg-surface-3 disabled:cursor-default disabled:opacity-60`;

/* The two ways out say what they do in a sentence, so on a narrow screen the label wraps inside the button rather than past it: the height grows, never under 44px on a touch screen. */
const WAY = BUTTON.replace("h-7 pointer-coarse:h-11", "min-h-7 pointer-coarse:min-h-11 max-w-full py-1 text-left");
const PRIMARY = WAY.replace("border-line-hi bg-surface", "border-brand bg-brand text-brand-ink").replace("text-fg no-underline", "no-underline")
  .replace("hover:enabled:bg-surface-3", "hover:enabled:bg-brand-2 hover:enabled:border-brand-2");

export function FailedTurn({ text, kept, reason, refusal, backAt, onRetry, onSendWithout }: {
  text: string;
  /** The words it had already written before it stopped, drawn as the answer under the note; absent when it had written none. */
  kept?: string;
  /** Why it failed, as the server names it (`model_unavailable`, `crash`...). */
  reason?: string;
  /** The facts behind a refusal, when the server has them. */
  refusal?: Refusal | null;
  /** When the model is back, if it is cooling (`modelBackAt`). */
  backAt?: number | null;
  onRetry?: () => void;
  /** Ask the same question again with this plugin's tools left out: this turn only. */
  onSendWithout?: (plugin: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const wait = useSecondsUntil(backAt);
  const pickAnother = usePickAnotherModel();
  /* A CARD THE OWNER DENIED CLOSED THIS RUN: it is what the owner chose, not a failure, so it says they declined and offers Retry only when its own words say asking again works (a denied cloud ask). */
  const declined = text.startsWith(DENIED);
  /* THE WORDS IT HAD WRITTEN BEFORE IT STOPPED are the answer, drawn under the note: the first paragraph is why it stopped, never the first line of the answer. */
  const [sentence = "", ...rest] = (declined ? `You declined this.${text.slice(DENIED.length)}` : text).split(/\n\n+/);
  /* A TOOLS REFUSAL's second paragraph is the numbers, said under the sentence; everything after it is the account, behind Why. */
  const tools = refusal?.reason === "tools_fill_window";
  const numbers = tools ? rest[0] : undefined;
  const more = (tools ? rest.slice(1) : rest).join("\n\n");
  const hasMore = Boolean(more || reason);
  const plugin = tools ? refusal?.plugin : null;
  return (
    <>
    <div data-testid="failed-turn" data-refusal={tools ? refusal?.reason : undefined}
      className={`my-1 rounded-m border bg-surface-2 px-3.5 py-3 ${tools ? "border-stop/30" : "border-line"}`}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <span className={tools ? "text-stop" : "text-fg-dimmer"}><Icon name="info" size={15} /></span>
        <p role="alert" className={`m-0 min-w-0 flex-1 text-ui ${tools ? "font-[550] text-stop" : "text-fg"}`}>{sentence}</p>
        {tools ? null : (
          <>
            {onRetry && (!declined || text.includes(ASK_AGAIN)) ? <RetryButton wait={wait} onRetry={onRetry} /> : null}
            {hasMore ? <WhyButton open={open} onToggle={() => setOpen(!open)} /> : null}
          </>
        )}
      </div>
      {refusal?.reason === "key_refused" ? (
        <div className="mt-2 pl-[1.625rem]">
          <Link to="/models#providers" className={BUTTON}><Icon name="key" size={15} />Check the model&rsquo;s sign-in</Link>
        </div>
      ) : null}
      {refusal?.reason === "no_model_allowed" ? (
        <div className="mt-2 pl-[1.625rem]">
          <Link to="/models#providers" className={BUTTON}><Icon name="spark" size={15} />Allow a model in Models</Link>
        </div>
      ) : null}
      {refusal?.reason === "proxy_refused" && refusal.says ? (
        <p data-testid="failed-proxy" className="m-0 mt-1.5 pl-[1.625rem] text-body text-fg-dim">{refusal.says}</p>
      ) : null}
      {tools ? (
        <>
          {numbers ? <p data-testid="failed-numbers" className="m-0 mt-1.5 pl-[1.625rem] text-body text-fg-dim">{numbers}</p> : null}
          {plugin && (onSendWithout || onRetry) ? <Ways plugin={plugin} onSendWithout={onSendWithout} onRetry={onRetry} /> : null}
          <div className="mt-2 flex flex-wrap items-center gap-2 pl-[1.625rem]">
            {plugin ? (
              <Link to={`/plugins/${encodeURIComponent(plugin)}`} className={BUTTON}>
                <Icon name="plugins" size={15} />Open {titleOf(plugin)}&rsquo;s tools
              </Link>
            ) : null}
            {pickAnother ? (
              <button type="button" onClick={pickAnother} className={BUTTON}><Icon name="spark" size={15} />Pick another model</button>
            ) : null}
            {onRetry ? <RetryButton wait={wait} onRetry={onRetry} /> : null}
            {hasMore ? <WhyButton open={open} onToggle={() => setOpen(!open)} quiet /> : null}
          </div>
        </>
      ) : null}
      {open ? (
        <div data-testid="failed-details" className="mt-3 border-t border-line pt-3 text-body text-fg-dim">
          {reason ? <p data-testid="failed-reason" className="m-0 mb-2 font-mono text-meta text-fg-dimmer">{reason.replace(/_/g, " ")}</p> : null}
          {more ? <Markdown source={more} /> : null}
        </div>
      ) : null}
    </div>
    {kept ? (
      <section data-testid="failed-kept" className="mt-3">
        <p className="m-0 mb-1 text-meta text-fg-dimmer">{KEPT}</p>
        <Markdown source={kept} />
      </section>
    ) : null}
    </>
  );
}

/** The two ways out that need no thinking: the question again without the plugin's tools, and the plugin's write and send tools Off with the question again. */
function Ways({ plugin, onSendWithout, onRetry }: { plugin: string; onSendWithout?: (plugin: string) => void; onRetry?: () => void }) {
  const off = useWriteSendOff(plugin);
  const say = useSayWithUndo();
  const title = titleOf(plugin);
  const turnOffAndRetry = async () => {
    const done = await off.turnOff();
    if (!done) return;
    say?.(`${title}\u2019s write and send tools are off.`, () => { void done.putBack(); });
    onRetry?.();
  };
  return (
    <div className="mt-3 flex flex-wrap items-center gap-2 pl-[1.625rem]">
      {onSendWithout ? (
        <button type="button" onClick={() => onSendWithout(plugin)} className={PRIMARY}
          title={`Sends this message again without ${title}\u2019s tools. Only this once: nothing you set changes.`}>
          <Icon name="arrow-up" size={15} />Send without {title}&rsquo;s tools
        </button>
      ) : null}
      {onRetry && off.available ? (
        <button type="button" disabled={off.busy} onClick={() => { void turnOffAndRetry(); }} className={WAY}
          title={`Switches ${title}\u2019s write and send tools Off, then asks again. You can put them back.`}>
          <Icon name="ban" size={15} />Turn off {title}&rsquo;s write and send tools
        </button>
      ) : null}
      {off.failed ? <p role="alert" className="m-0 text-meta text-stop">{off.failed}</p> : null}
    </div>
  );
}

function RetryButton({ wait, onRetry }: { wait: number; onRetry: () => void }) {
  return (
    <button type="button" disabled={wait > 0} onClick={onRetry}
      title={wait > 0 ? "The model is busy; Retry opens when it is back" : "Ask the same question again"} className={BUTTON}>
      <Icon name="refresh" size={15} />{wait > 0 ? `Retry in ${waitWords(wait)}` : "Retry"}
    </button>
  );
}

function WhyButton({ open, onToggle, quiet }: { open: boolean; onToggle: () => void; quiet?: boolean }) {
  return (
    <button type="button" aria-expanded={open} onClick={onToggle}
      className={`inline-flex h-7 pointer-coarse:h-11 cursor-pointer items-center gap-1.5 rounded-in border-0 bg-transparent px-2.5
                  text-body font-[550] text-fg-dimmer hover:bg-surface-3 hover:text-fg aria-expanded:bg-brand-soft aria-expanded:text-brand ${quiet ? "ml-auto" : ""}`}>
      <Icon name="layers" size={15} />Why
    </button>
  );
}
