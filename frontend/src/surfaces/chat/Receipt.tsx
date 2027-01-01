/* THE RECEIPT UNDER AN ANSWER: TWO FACTS, AND THE REST UNDER DETAILS. On the line after the answer bar's buttons
 * (`./AnswerBar.tsx`) it says the model, and where the answer went: "Left this machine: <where>", else "Stayed on this machine". The calls, the
 * models passed over, the context, the first word and the reuse, the usage and the cost are drawn only while the bar's Details is open (`detailed`),
 * beside the trace that button unfolds: moved, never dropped. What qualifies the where (a plugin call with no hosts recorded, a receipt that is not
 * final) stays in sight, because without it the one fact shown could overclaim "stayed". It only reports.
 *
 * `--sent` marks hosts the turn's calls could reach, `--here` marks what stayed on this machine. Neither hue says safe or unsafe: green
 * is only "this did not leave", and a plugin that stayed here may still have read a file.
 */
import { useState } from "react";

import { Icon } from "../../kernel/ui/Icon";
import { usd } from "../../kernel/lib/format";
import { pluginName } from "../../kernel/lib/pluginName";
import { usePluginNames } from "../../kernel/lib/pluginNames";

import { EndpointHost } from "./Endpoint";

import { billedWord, contextWord, sentWord } from "./contextFacts";
import { notPricedOf, priceWord, speedWord, thoughtWord, usageWord, webNames, type Facts } from "./receiptFacts";

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** The prototype's `$0.012`: `usd` keeps four places, so one trailing zero goes ("$0.0040" reads "$0.004"). */
const dollars = (value: number) => {
  const text = usd(value);
  return text.includes(".") && text.endsWith("0") && Math.abs(value) < 1 ? text.slice(0, -1) : text;
};

/** What "Left this machine" means, in the turn's own facts: a web page it read is named by its host, and a plugin's hosts are its room's allowlist, not a log of what it sent. */
const PLUGINS_REACH = "These are the places this answer's tools could reach. A connector's list is where its sandbox may go, not a log of what it sent.";
export function leftExplained(facts: Pick<Facts, "left" | "pages" | "fetched" | "searched">, modelsLeft: boolean): string {
  const web = facts.fetched ? `This answer used a web page${facts.pages.length ? `: ${facts.pages.join(", ")}` : ""}.${facts.searched ? " It also searched the web." : ""}`
    : facts.searched ? "This answer used a web search." : "";
  const others = facts.left.some((name) => name !== "web") || modelsLeft;
  return [web, others || !web ? PLUGINS_REACH : ""].filter(Boolean).join(" ");
}

/** "Left this machine: a, b": the label, then each name, the model's endpoints drawn from the provider list. */
function Where({ icon, label, id, tone, names, endpoints, models, hint, open, onHint }: {
  icon: "external" | "home"; label: string; id: string; tone: string; names: string[]; hint?: string;
  endpoints: { slug: string; left: boolean }[]; models: Record<string, string>;
  /** With a hint, the label is a button that opens it: a title alone is hover, which a phone has not got. */
  open?: boolean; onHint?: () => void;
}) {
  const items = [
    ...names.map((name) => <span key={name}>{name}</span>),
    ...endpoints.map((e) => <EndpointHost key={e.slug} slug={e.slug} left={e.left} model={models[e.slug]} />),
  ];
  if (!items.length) return null;
  return (
    <span className={tone} data-testid={`receipt-${id}`} title={hint}>
      <Icon name={icon} size={12} />
      <span className="min-w-0 break-words">
        {hint ? <button type="button" aria-expanded={open} aria-label={`What ${label} means`} onClick={onHint}
          className="cursor-pointer border-0 bg-transparent p-0 font-[inherit] text-inherit underline decoration-dotted underline-offset-2">{label}:</button> : `${label}:`}{" "}{items.map((item, i) => (
        <span key={i}>{i ? ", " : ""}{item}</span>))}</span>
    </span>
  );
}

/** Why the receipt is not final: a background task the turn started has not ended, and may go anywhere. */
const STILL_GOING = "A background task this turn started is not over, so where it went is not final.";
/** Why the receipt of a turn that is still running says partial: its figures may still grow. A done turn never says partial. */
const NOT_FINAL = "Not final: this turn is still going, so these figures may still grow.";
/** On a phone the model and where the answer went are under Details: four rows per answer was most of the screen. */
const PHONE_FOLDS = "max-nav:hidden!";
/** A call that recorded nothing about where it went, in one plain line and, behind Why, what that means: it is counted under neither Left nor Stayed. */
export const UNRECORDED = {
  model: "not recorded whether this left the machine",
  plugin: "not recorded where a connector call could reach",
  why: (plugin: boolean, model: boolean) => [
    plugin ? "A connector call was made and the places its sandbox could reach were not saved with it." : "",
    model ? "The model call behind this answer did not save which endpoint answered it, as an older answer may not." : "",
    "So it is counted under neither Left this machine nor Stayed on this machine.",
  ].filter(Boolean).join(" "),
};

export function Receipt({ facts, partial, detailed = false }: { facts: Facts; partial: boolean;
  /** The bar's Details is open: the figures behind the two facts are drawn too. */
  detailed?: boolean }) {
  const plugins = usePluginNames();
  const [explained, setExplained] = useState(false);
  const [unknownWhy, setUnknownWhy] = useState(false);
  const away = facts.endpoints.filter((e) => e.left);
  /* "web" is the fact, a page's host or "a web search" is the word: the receipt names what the answer read. */
  const leftNames = facts.left.flatMap((name) => (name === "web" ? webNames(facts) : [name]));
  const why = leftExplained(facts, away.length > 0);
  /* A call that recorded nothing is in neither list: it is counted on the quiet line below (`core/util/stayed.py`). */
  const home = facts.endpoints.filter((e) => !e.left && !e.unsaid);
  const going = facts.open > 0;
  const price = priceWord(facts, dollars);
  const speed = speedWord(facts);
  const usage = usageWord(facts);
  const context = contextWord(facts.context ?? null);
  const billed = billedWord(facts.context ?? null);
  const sent = sentWord(facts.context ?? null);
  const thought = thoughtWord(facts);
  const counts = [plural(facts.calls, "call"),
    facts.asked ? `${facts.asked} asked` : null,
    facts.waiting ? `${facts.waiting} waiting` : null,
    facts.refused ? `${facts.refused} refused` : null].filter(Boolean).join(" · ");
  const leftsAny = leftNames.length > 0 || away.length > 0;
  const stayedLine = <Where icon="home" label="Stayed on this machine" id="stayed" tone={detailed ? "text-here" : `text-here ${PHONE_FOLDS}`} names={facts.stayed.map((name) => pluginName(name, plugins))} endpoints={home} models={facts.models} />;
  return (
    <div data-testid="receipt"
      className="ml-1.5 flex max-w-full flex-wrap items-center gap-x-3 gap-y-1 text-meta tnum text-fg-dimmer
                 [&>span]:inline-flex [&>span]:items-center [&>span]:gap-1">
      {facts.model ? <span data-testid="receipt-model" className={detailed ? undefined : PHONE_FOLDS}><Icon name="spark" size={12} />{facts.model}</span> : null}
      <Where icon="external" label="Left this machine" id="left" tone={detailed ? "text-sent" : `text-sent ${PHONE_FOLDS}`} names={leftNames} endpoints={away} models={facts.models} hint={why}
        open={explained} onHint={() => setExplained((on) => !on)} />
      {/* STAYED IS THE SECOND FACT ONLY WHEN NOTHING LEFT: a turn that left and also stayed says where it left, and where it stayed is a detail. */}
      {leftsAny ? null : stayedLine}
      {/* ONE PLAIN LINE, THE DETAIL BEHIND WHY: "a model call did not record where it ran" read as a fault; what the owner needs is whether this left the machine. */}
      {facts.unrecorded || facts.unsaid ? (
        <span>
          <span data-testid="receipt-unrecorded">{facts.unrecorded ? UNRECORDED.plugin : UNRECORDED.model}</span>
          <button type="button" aria-expanded={unknownWhy} onClick={() => setUnknownWhy((on) => !on)}
            className="cursor-pointer border-0 bg-transparent p-0 text-meta text-fg-dim underline underline-offset-2 hover:text-fg">Why?</button>
        </span>
      ) : null}
      {unknownWhy ? <p data-testid="receipt-unrecorded-why" className="m-0 basis-full">{UNRECORDED.why(Boolean(facts.unrecorded), Boolean(facts.unsaid))}</p> : null}
      {/* NEVER ONCE DONE: a helper still going after the answer is said by its own row, above. */}
      {partial ? <span data-testid="receipt-partial" title={going ? STILL_GOING : NOT_FINAL}>partial</span> : null}
      {explained ? <p data-testid="receipt-could-reach" className="m-0 basis-full">{why}</p> : null}
      {/* THE FIGURES, while Details is open. In the page either way (hidden, not removed), so a reader of the record finds them where they were. */}
      <div data-testid="receipt-details" hidden={!detailed} className="basis-full">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 [&>span]:inline-flex [&>span]:items-center [&>span]:gap-1">
          <span data-testid="receipt-calls">{counts}</span>
          {facts.passedOver.length ? (
            <span data-testid="receipt-passed-over" title="The chain tried these first and went on to the model beside them.">
              {facts.passedOver.join(", ")} did not answer
            </span>
          ) : null}
          {leftsAny ? stayedLine : null}
          {context ? <span data-testid="receipt-context" title="How full the model's window was on this turn's last call, as OpenAssist measures the request: the same size that decides when earlier messages are summarised. The tokens themselves when the window is not known. A rebuild is a pass that summarised or cleared old output, so the cache was started again on purpose; a cache miss is a call that lost the cache with no pass to explain it.">{context}</span> : null}
          {sent ? <span data-testid="receipt-sent" title="The last call's request by part, as OpenAssist estimates it before sending. The provider's own count can differ.">{sent}</span> : null}
          {thought ? <span data-testid="receipt-thought" title="What the model wrote on this turn, as the provider counted it, and how much of that was hidden thinking. Thinking is billed as output.">{thought}</span> : null}
          {billed ? <span data-testid="receipt-billed" title="What the provider counted for that call. A gateway in front of the model can add its own steps to it, so it can be more than the request OpenAssist sent.">{billed}</span> : null}
          {speed ? <span data-testid="receipt-speed" title="How long the model took to say its first word, and how much of what it read it had already read in this conversation.">{speed}</span> : null}
          {usage ? <span data-testid="receipt-usage" title="The provider did not say how many tokens these calls read or wrote. The figures above leave them out, and a cache miss is not counted for them.">{usage}</span> : null}
          {price ? <span data-testid="receipt-price" title={notPricedOf(facts)}>{price}</span> : null}
        </div>
      </div>
    </div>
  );
}
