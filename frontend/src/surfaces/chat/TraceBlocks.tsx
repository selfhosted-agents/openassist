/* THE THREE BLOCKS UNDER A TRACE, as the prototype's page draws them: what left this machine, what stayed, and the tokens and cost; and the
 * key to the bar colours. They are the receipt's own facts (`receiptFacts.ts`, the same function the line under the answer reads), so the
 * blocks and the receipt cannot disagree: what was read and the cache share are the turn's own model calls, as the receipt's "reused" counts
 * them, the side calls (the safety check, a summary) have their own line, and the cost is all of them. A fact the rows do not carry is a
 * missing line, never a guessed one.
 */
import type { ReactNode } from "react";

import { cachedShare, num } from "../../kernel/lib/format";
import { pluginName } from "../../kernel/lib/pluginName";
import { usePluginNames } from "../../kernel/lib/pluginNames";
import { madeCall } from "../../kernel/lib/price";
import { Icon } from "../../kernel/ui/Icon";

import { EndpointHost } from "./Endpoint";
import { notPricedOf, priceWord, receiptOf, webNames } from "./receiptFacts";

import type { TraceStep } from "../../contract/wire";

type ModelStep = Extract<TraceStep, { kind: "model_call" | "model_skip" }>;

function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <h5 className="m-0 mb-1.5 text-eyebrow font-bold uppercase tracking-wide text-fg-dimmer">{title}</h5>
      <ul className="m-0 flex list-none flex-col gap-1 p-0 text-body text-fg-dim">{children}</ul>
    </div>
  );
}

function Line({ icon, children }: { icon?: "external" | "home"; children: ReactNode }) {
  return (
    <li className="flex items-start gap-1.5">
      {icon ? <span className="mt-0.5 shrink-0"><Icon name={icon} size={12} /></span> : null}
      <span className="min-w-0 break-words">{children}</span>
    </li>
  );
}

export function TraceBlocks({ steps }: { steps: TraceStep[] }) {
  const plugins = usePluginNames();
  const facts = receiptOf(steps as Parameters<typeof receiptOf>[0], null, null, false);
  /* A CALL THAT WAS MADE (`madeCall`): a skipped member, a run's closing row, a pause and a resume's stamp made none. */
  const models = steps.filter((s): s is ModelStep => s.kind === "model_call" && madeCall(s));
  const own = models.filter((s) => !s.overhead);
  const side = models.filter((s) => s.overhead);
  const total = (list: ModelStep[], pick: (s: ModelStep) => number | undefined) => list.reduce((n, s) => n + Number(pick(s) || 0), 0);
  /* WHAT THE MODEL READ IS THE FRESH PART PLUS THE CACHED PART (a step's `tokens_in` is only the part not from the cache, `core/cost/metering.event_for`), OF THE TURN'S OWN
     CALLS: the receipt's `read` and `cached`, so the share here is its "reused". A side call's reading is the control plane's and would move the share off it. */
  const share = cachedShare(facts.read, facts.cached);
  const sideRead = total(side, (s) => s.tokens_in) + total(side, (s) => s.cache_read);
  const away = facts.endpoints.filter((e) => e.left);
  /* THE BLOCKS ARE THE RECEIPT'S FACTS: a call that recorded nothing is named in neither, and counted on one quiet line. */
  const home = facts.endpoints.filter((e) => !e.left && !e.unsaid);
  const notRecorded = facts.unrecorded + facts.unsaid;
  const going = facts.open > 0;
  const price = priceWord(facts, (usd) => `$${usd.toFixed(3)}`) ?? "$0.000";
  return (
    <div data-testid="trace-blocks" className="grid gap-4 border-t border-line px-4 py-3 @min-[43rem]:grid-cols-3">
      <Block title="Left this machine">
        {facts.left.flatMap((host) => (host === "web" ? webNames(facts) : [host])).map((host) => <Line key={host} icon="external"><span className="font-mono">{host}</span></Line>)}
        {away.map((e) => <Line key={e.slug} icon="external"><EndpointHost slug={e.slug} left model={facts.models[e.slug]} />: {e.side ? "a side call" : "the chat model"}</Line>)}
        {/* What the rows record, and no more: a call that recorded no hosts (or no place) could have gone anywhere, so the line says that it is not known. */}
        {notRecorded ? <Line><span data-testid="trace-not-recorded">{`Where ${notRecorded === 1 ? "1 call" : `${notRecorded} calls`} went is not recorded.`}</span></Line> : null}
        {!facts.left.length && !away.length && !going && !notRecorded ? <Line>No call is recorded as leaving this machine.</Line> : null}
        {going ? (
          <Line><span data-testid="trace-still-going">{facts.open === 1 ? "A background task is" : `${facts.open} background tasks are`} not over, so this is not final.</span></Line>
        ) : null}
      </Block>
      <Block title="Stayed here">
        {facts.stayed.map((name) => <Line key={name} icon="home">{pluginName(name, plugins)}</Line>)}
        {home.map((e) => <Line key={e.slug} icon="home"><EndpointHost slug={e.slug} left={false} />: {e.side ? "a side call" : "the chat model"}</Line>)}
        {/* The control plane's own local thinking is the green row the trace draws for it, so the block names it too. */}
        {/* A SIDE CALL BY ITS JOB, then its model: "Ollama on this machine: safety check (qwen2.5:7b), a side call, not the chat". */}
        {facts.thinking.map((t) => <Line key={`${t.slug}|${t.says}`} icon="home"><EndpointHost slug={t.slug} left={false} />{t.says ? `: ${t.says}` : ""}{t.model ? ` (${t.model})` : ""}, a side call, not the chat</Line>)}
        {!facts.stayed.length && !home.length && !facts.thinking.length ? <Line>Nothing is named as staying here.</Line> : null}
      </Block>
      <Block title="Tokens and cost">
        {models.length ? (
          <>
            <Line>
              <span className="tnum">
                {num(facts.read)} read{facts.cached ? ` · ${num(facts.cached)} from cache${share === null ? "" : ` (${share}%)`}` : ""}
              </span>
            </Line>
            <Line><span className="tnum">{num(total(own, (s) => s.tokens_out))} written · {own.length} model call{own.length === 1 ? "" : "s"}</span></Line>
            {/* "READ" IS THE PROVIDER'S COUNT OF EVERY CALL; the receipt's Context is the last request as OpenAssist measured it. Where the provider counted that call otherwise (a
                gateway adds its own steps), both are said with what each counts. */}
            {facts.context?.billed !== undefined && facts.context.tokens !== undefined ? (
              <Line><span className="tnum" data-testid="trace-counts-differ">
                {`The provider counted ${num(facts.context.billed)} for the last call; Context counts the ${num(facts.context.tokens)} tokens sent.`}
              </span></Line>
            ) : null}
            {side.length ? (
              <Line><span className="tnum" data-testid="trace-side-calls">
                {side.length} side call{side.length === 1 ? "" : "s"}: {num(sideRead)} read · {num(total(side, (s) => s.tokens_out))} written
              </span></Line>
            ) : null}
            <Line><b className="tnum text-fg" title={notPricedOf(facts)}>{price}</b> <span className="text-fg-dimmer">{going ? "so far" : "this turn"}</span></Line>
          </>
        ) : <Line>No model call is recorded.</Line>}
      </Block>
    </div>
  );
}

/** The key to the bars: the colours the waterfall draws. */
export function TraceLegend() {
  const dot = (tone: string) => <i aria-hidden="true" className={`inline-block size-2 rounded-full ${tone}`} />;
  return (
    <p data-testid="trace-legend" className="m-0 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-line px-4 py-2 text-meta text-fg-dimmer">
      <span className="inline-flex items-center gap-1.5">{dot("bg-fg-dim")}Not placed, or in a box</span>
      <span className="inline-flex items-center gap-1.5">{dot("bg-here")}Stayed on this machine</span>
      <span className="inline-flex items-center gap-1.5">{dot("bg-sent")}Left this machine</span>
    </p>
  );
}
