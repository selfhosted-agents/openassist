/* The model pick, the pill in the composer's box (a property of the conversation, set where you type).
 *
 * A pill that names the model and opens the model menu (`kernel/ui/ModelMenu.tsx`, the one component Today's box, a task and Settings use too): Auto at the top with its reason,
 * then Local, Free cloud and Your endpoints, and "Manage models…" as the only way to the Models page. Auto is the owner's own chain, named by the member that would answer now;
 * nothing else picks a model (invariant 6: the user picks the model; nothing silently picks one for them). A model that is also in the chain carries the chain's health, and a cooling one
 * is not offered. The pill counts down while every member is busy and names the model again when one is back.
 */
import { memberSlug } from "../../kernel/lib/words";
import { AUTO_MODEL, answeredBy, healthWords, type ChainHealth, type ChainMember, type Health, type Listed } from "../../kernel/lib/modelchoice";
import { useNarrow } from "../../kernel/lib/useNarrow";
import { ModelMenu } from "../../kernel/ui/ModelMenu";
import { Button } from "../../kernel/ui/kit";
import { busyReason, useSecondsUntil, waitWords } from "./countdown";

export { AUTO_MODEL, answeredBy, healthWords, type Health, type Listed };

/** The chain's cooling member that is back soonest, when nobody answers now: what the pill counts down to. */
function backSoonest(chain?: ChainHealth | null): ChainMember | null {
  if (!chain || chain.answers_now) return null;
  const cooling = (chain.chain ?? []).filter((m) => m.unavailable_until_ms && busyReason(m.reason));
  return cooling.sort((a, b) => (a.unavailable_until_ms ?? 0) - (b.unavailable_until_ms ?? 0))[0] ?? null;
}

export function ModelPick({ model, onModel, chain, models, modelsError, onRetry, chainError, sheetOnly, open, onOpenChange, autoMode }: {
  model: string;
  onModel: (id: string) => void;
  /** The menu without the pill, opened from outside (`open`, `onOpenChange`): a card in the thread asks for it, and it is then the sheet: there is no pill to hang a popover from. */
  sheetOnly?: boolean;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  chain?: ChainHealth | null;
  models?: Listed[] | null;
  /** The read of `GET /models` failed: said beside the pick, with a retry. */
  modelsError?: string | null;
  onRetry?: () => void;
  chainError?: string | null;
  /** The conversation is in the Auto mode (how much runs unasked): the pill then never says "Auto" of the model, so two chips side by side do not read the same. */
  autoMode?: boolean;
  /** The chat-top spelling; kept for the callers that pass it. The menu's own link is the one way to Models. */
  compact?: boolean;
}) {
  const autoHead = answeredBy(AUTO_MODEL, chain);
  /* BUSY, NOT "NOBODY ANSWERS": a model that is cooling is back at a known moment, and the pill counts to it, then names the model again; "nobody answers now" is left for a chain with
     no member that will be back. */
  const back = backSoonest(chain);
  const wait = useSecondsUntil(back?.unavailable_until_ms);
  /* "NOBODY ANSWERS" IS ABOUT A CHAIN THAT HAS BEEN READ. Before its first answer (and the catalog's) the pill has nothing to say. */
  const chainRead = chain != null || Boolean(chainError);
  /* Nobody answers now, though a member is ready to be asked: each one's last try failed. */
  const failedLast = !chain?.answers_now && (chain?.chain ?? []).some((m) => m.available && m.last_failed);
  /* UNDER THE NAV WIDTH THE PILL HAS ROOM FOR A WORD (m5): the model's own name without its maker or its tag, and Auto is that name; the title says it whole. */
  const narrow = useNarrow();
  const short = (id: string) => (narrow ? memberSlug(id)[1].split("/").pop()!.split(":")[0]! : memberSlug(id)[1]);
  /* A MEMBER THAT WOULD BE ASKED FIRST BUT HAS NEVER ANSWERED IS NOT NAMED (`answeredBy`): Auto is then Auto, and "nobody answers now" is only for a chain that has no member to ask. */
  /* A FAILED LAST TRY IS SAID ON THE PILL when nobody answers now, even of a member that answered before and is asked first again: the failure is not only in the title. */
  /* BESIDE THE AUTO MODE THE MODEL IS NOT CALLED "AUTO": the mode's own button sits next to this pill, and two chips that read "Auto" are two different things said in one word. */
  const auto = autoMode ? "Your models" : "Auto";
  const label = model !== AUTO_MODEL ? short(model)
    : failedLast ? `${auto} · last try failed`
    : autoHead ? (narrow || autoMode ? short(autoHead) : `Auto · ${short(autoHead)}`)
    : chain?.answers_now ? auto
    : back ? (wait > 0 ? `Busy, ${waitWords(wait)}` : autoMode ? short(back.model) : `Auto · ${short(back.model)}`)
    : chainRead ? `${auto} · nobody answers now` : auto;
  /* THE PILL NAMES WHO IS ASKED FIRST, and says in a sentence who answers if that one fails again (the chain's own note), so the label is where the next message goes. */
  const title = chainError ? `the chain did not load: ${chainError}`
    : `this conversation's model: ${model === AUTO_MODEL ? (autoHead ?? "Auto") : model}${model === AUTO_MODEL && chain?.note ? `. ${chain.note}` : ""}`;
  const menu = <ModelMenu value={model} onChange={onModel} models={models ?? []} chain={chain} label={label} title={title} open={open} onOpenChange={onOpenChange} bare={sheetOnly} />;
  if (sheetOnly) return menu;
  return (
    <span className="inline-flex flex-wrap items-center gap-x-2 gap-y-1 min-w-0">
      {menu}
      {modelsError ? (
        <span role="alert" title={modelsError} className="inline-flex min-w-0 items-center gap-2 text-meta text-stop">
          <span className="truncate">Could not read the models: {modelsError}</span>
          {onRetry ? <Button size="xs" onClick={onRetry}>Retry</Button> : null}
        </span>
      ) : null}
    </span>
  );
}
