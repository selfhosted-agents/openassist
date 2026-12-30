/* THE CARD'S DETAILS, closed until the owner opens them: the tool's own name and the call's raw signature, the guard's reason, why it asked, the
 * reviewer's verdict and the folder the call was made in. Nothing here is dropped from the card, only folded under its sentence and its exact action,
 * and the box above still shows every argument a tap signs. A reviewer that flagged a risk keeps its one line OUTSIDE the fold
 * (`CriticFlag`), after the call and labelled as the reviewer's note: the card leads with what the wall decided (`WallSays`), never with an opinion.
 *
 * Every value is drawn as text (`Shown`): the row is the agent container's to rewrite. */
import type { ReactNode } from "react";
import { Link, useInRouterContext } from "react-router-dom";

import type { Approval } from "../lib/approvaltypes";
import { maskedLike } from "../lib/boxmask";
import { pluginTitle, shortTool, type Named } from "../lib/pluginName";
import { plainWire } from "../lib/words";
import { Fold } from "../ui/kit";
import { Shown } from "../ui/Shown";
import { WorkingFolder } from "../ui/WorkingFolder";
import { isFetchedCode } from "./cardWords";
import { criticWords, reviewerShown, reviewerSkipped } from "./words";

/** The reviewer's note when it challenged the call, as one line a person reads ("Reviewer's note: <its reason>"), or that it did not answer. Null when
 *  it agreed or nobody judged the card. Labelled as the reviewer's: it is an opinion on the call, never the wall's reason, and it can be wrong. */
export function criticFlag(row: Pick<Approval, "critic_verdict" | "critic_reason">): string | null {
  /* NO ANSWER IS NOT AGREEMENT: a card the second check could not judge says so in sight, so it never looks like one it agreed with. */
  /* AN OBJECTION THAT DID NOT COUNT is not silence either (`critic.review`: a reason too short, or a replace claimed of a create, gate 4 defect 4): its own
     words, under Details, say what it was. Words only: the reason column is the agent's to rewrite, and this changes no button. */
  if (reviewerSkipped(row)) return null;
  if (row.critic_verdict === "unavailable") {
    return (row.critic_reason ?? "").startsWith("challenge discarded:") ? "Reviewer's note: it objected, and its objection did not count."
      : "Reviewer's note: the second check did not answer for this call.";
  }
  if (row.critic_verdict !== "challenge") return null;
  const why = (row.critic_reason ?? "").replace(/\s+/g, " ").trim();
  return why ? `Reviewer's note: ${why}` : "Reviewer's note: it flagged this call.";
}

export function CriticFlag({ row }: { row: Approval }) {
  const flag = criticFlag(row);
  if (!flag) return null;
  return (
    <p data-testid="approval-critic-flag" role="note" className="m-0 mt-1.5 border-l-2 border-line-hi pl-2 text-meta text-fg-dim [overflow-wrap:anywhere]">
      <Shown text={maskedLike(row)(flag)} />
    </p>
  );
}

export function CardDetails({ row, heldBy, folder = null }: { row: Approval; heldBy: string; folder?: string | null }) {
  const critic = reviewerShown(row) ? criticWords(row) : undefined;
  /* WHAT THE BOX HIDES IS HIDDEN HERE TOO (`boxmask`): the guard's words quote the call's raw values, and a folder the box wrote as «redacted» read whole under it. */
  const mask = maskedLike(row);
  /* A "grant" preview (`card_view`'s kind for the argument-less rules) is headlined from `executor_inputs`, and that headline is what a tap binds. `reason` is a column
     the agent can rewrite freely without touching that binding, so it stays off for exactly this kind, as the terminal listing leaves it off. */
  const reason = row.reason && row.preview?.kind !== "grant" ? mask(plainWire(row.reason)) : "";
  return (
    <Fold label="Details" testId="approval-details" className="mt-2 text-meta">
      <div className="mt-1 flex flex-col gap-1 text-meta text-fg-dim">
        {row.tool ? (
          <p data-testid="approval-tool" className="m-0 font-mono text-fg-dimmer [overflow-wrap:anywhere]">
            <Shown text={shortTool(row.tool, row.plugin)} />{shortTool(row.tool, row.plugin) !== row.tool ? <> · <Shown text={row.tool} /></> : null}
          </p>
        ) : null}
        {/* The guard's own sentence for the call: it may quote the call's values, so it is here and never the card's first line. */}
        {row.sentence ? <p data-testid="approval-sentence" className="m-0"><Shown text={mask(row.sentence)} /></p> : null}
        {reason ? (
          <p data-testid="approval-reason" className="m-0"><Shown text={reason} /></p>
        ) : null}
        {/* Why it asked: the risk and the rail that held it, in the words `heldBy` says them, as the prototype's rule chip. */}
        <p className="m-0 flex flex-wrap items-center gap-2 text-fg-dimmer">
          <span>Why it asked</span><span className="rounded-sm bg-surface-3 px-2 py-0.5 text-fg-dim"><Shown text={heldBy} /></span>
        </p>
        {/* THE REVIEWER'S OPINION, when it gave one: advice on this action, never a verb (`critic.py`: it cannot approve or deny). Model-written, so drawn as text. */}
        {critic ? <p data-testid="approval-critic" className="m-0"><Shown text={mask(`Reviewer: ${critic}`)} /></p> : null}
        {/* The folder the call was made in, when the box no longer says it (`cardframe.liftedScratchDir`): bound by the tap, so never dropped, and no line on the face. */}
        <WorkingFolder path={folder} />
      </div>
    </Fold>
  );
}

/* ------------------------------------------------------------ the short card: three lines, and Details in four rows -- */

/** The third line, from the sentinel's signed verdict (`modeverdict.recommendation`): "Guard: low risk", or "Guard: unverified" for one that does not verify. */
export function recommendationWords(row: Pick<Approval, "recommendation" | "lines">): string | null {
  /* THE SERVER'S LINE when it wrote the four (`Approval.lines`): advice, not a status word. */
  if (row.lines?.recommends) return row.lines.recommends;
  const said = row.recommendation;
  if (!said) return null;
  return said.source === "guard" ? `Guard: ${said.text}` : "Guard: unverified";
}

/** The reviewer, only when it objected on a card that leaves the sandbox (`approval_queue._reviewer_line`): one line, "AI opinion · <model>: …". Text, never a verb. */
export function reviewerWords(row: Pick<Approval, "reviewer" | "effect" | "tool" | "critic_verdict">): string | null {
  if (!reviewerShown(row)) return null;
  const says = (row.reviewer?.says ?? "").replace(/\s+/g, " ").trim();
  if (!says) return null;
  return `AI opinion · ${row.reviewer?.model || "reviewer"}: ${says}`;
}

/** What each allow on this card writes, in the owner's words: the Details row a tap is judged by. */
export function grantWords(row: Pick<Approval, "scopes" | "chat_offer" | "parked" | "rule" | "plugin">, plugins: readonly Named[] = []): string[] {
  const scopes = row.parked ? ["once"] : row.scopes ?? ["once", "run"];
  const offer = row.chat_offer;
  if (row.rule === "SPACE:elsewhere" && scopes.includes("chat")) {
    const name = row.plugin ? pluginTitle(row.plugin, plugins) : "this connector";
    return ["Allow once: this call only.", `Allow ${name} reads in this chat: reads only, until Start clean.`];
  }
  // Fetched code: Allow once is that line alone, and the task's yes covers any line that runs the download, not one call.
  const fetched = isFetchedCode(row) && scopes.includes("run");
  return [
    fetched ? "Allow once: this line only; the next line that runs this download asks again." : "Allow once: this exact call, once; nothing is kept.",
    ...(fetched ? ["Allow for this task: this task's lines may run this download without asking."]
      : scopes.includes("run") && !(offer && scopes.includes("chat")) ? ["Allow for this task: this same call may repeat until the task ends."] : []),
    ...(offer && scopes.includes("chat") ? [`Allow ${offer.words} in this chat: until Start clean.`] : []),
    ...(offer && scopes.includes("chat-prefix") && offer.prefixes.length
      ? [`Don't ask again: commands that start with ${offer.prefixes.map((p) => `“${p}”`).join(", ")}, in this chat, until Start clean.`] : []),
    ...(scopes.includes("always") ? ["Always allow: sets this tool to Allow, for every chat."] : []),
  ];
}

/** THE CARD'S FACE: four labelled lines from the server's table (`Approval.lines`): What, Why it asks, Risk, Recommends; a card with none (an older
 *  read) keeps what (the call in plain words), the risk and the Guard's recommendation. The reviewer only when it objects, and never on a read. Drawn as text,
 *  through the card's redaction. */
export function CardLines({ row, what, risk }: { row: Approval; what: string; risk: string | null }) {
  const mask = maskedLike(row);
  const lines = row.lines;
  const guard = recommendationWords(row);
  const ai = reviewerWords(row);
  const unchecked = row.recommendation?.source === "unverified" && (!lines || lines.recommends.startsWith("Couldn't be checked"));
  const line = "m-0 grid grid-cols-[6.5rem_minmax(0,1fr)] gap-x-2 max-nav:grid-cols-[5.5rem_minmax(0,1fr)]";
  return (
    <div data-testid="approval-lines" className="mb-1 flex flex-col gap-0.5 text-body">
      {lines ? null : <p className={line}><span className="text-fg-dimmer">What</span>
        <span data-testid="approval-what" className="font-medium text-fg [overflow-wrap:anywhere]"><Shown text={mask(what)} /></span></p>}
      {lines ? <p className={line}><span className="text-fg-dimmer">Why it asks</span>
        <span data-testid="approval-why" className="text-fg [overflow-wrap:anywhere]"><Shown text={`${lines.why}.`} /></span></p> : null}
      {(lines?.risk ?? risk) ? <p className={line}><span className="text-fg-dimmer">Risk</span>
        <span data-testid="approval-risk" className={`${row.risk === "contained" || (lines && row.risk !== "irreversible") ? "text-fg" : "text-signal"} [overflow-wrap:anywhere]`}>
          <Shown text={lines ? `${lines.risk}.` : risk!} /></span></p> : null}
      {guard ? <p className={line}><span className="text-fg-dimmer">Recommends</span>
        <span className="flex min-w-0 items-baseline gap-2">
          <span data-testid="approval-recommendation" className={unchecked ? "text-stop" : "text-fg"}>{lines ? `${guard}.` : guard}</span>
          {lines ? <span data-testid="approval-guard" className="ml-auto shrink-0 text-meta text-fg-dimmer" title={GUARD_TIP}>Guard ⓘ</span> : null}
        </span></p> : null}
      {ai ? <p data-testid="approval-reviewer" role="note" className="m-0 mt-0.5 border-l-2 border-line-hi pl-2 text-meta text-fg-dim [overflow-wrap:anywhere]">
        <Shown text={mask(ai)} /></p> : null}
    </div>
  );
}

/** What the "Guard" mark beside Recommends says on hover. */
export const GUARD_TIP = "Fixed rules in a separate process. Not an AI opinion.";

/** The rule as a chip that opens History's tool calls filtered to it: the code never on the card's face. */
export function RuleChip({ rule }: { rule: string }) {
  const to = `/activity/audit?rule=${encodeURIComponent(rule)}`;
  const look = "mr-1.5 inline-block rounded-sm bg-surface-3 px-1.5 font-mono text-fg-dim no-underline hover:underline";
  /* A card drawn outside the app's router (a test, an embed) links plainly. */
  return useInRouterContext()
    ? <Link to={to} data-testid="approval-rule-chip" className={look}><Shown text={rule} /></Link>
    : <a href={to} data-testid="approval-rule-chip" className={look}><Shown text={rule} /></a>;
}

/** One sentence says the other: the same words, whatever the case, spacing or full stop. */
const says = (a: string, b: string) => {
  const norm = (t: string) => t.replace(/\s+/g, " ").replace(/[.\s]+$/, "").trim().toLowerCase();
  return Boolean(norm(a) && norm(b)) && (norm(a).includes(norm(b)) || norm(b).includes(norm(a)));
};

/** DETAILS, IN THE ORDER A CARD IS JUDGED: the exact call (the box, passed in, the one place it is drawn), where it runs, what each of this card's
 *  buttons does, then the rule's sentence and the call's own reason, each said once and never twice with What it does. The reviewer only where it says
 *  something, never on a read. The rule's id is a chip under Technical, last. `open` is the card's: a call the What line does not say whole opens it, and
 *  Allow waits for it. */
export function ShortDetails({ row, call, rule, where, open, onOpenChange, plugins = [] }: {
  row: Approval; call: ReactNode; rule: ReactNode; where: ReactNode; open: boolean; onOpenChange: (open: boolean) => void; plugins?: readonly Named[];
}) {
  const critic = reviewerShown(row) ? criticWords(row) : undefined;
  const mask = maskedLike(row);
  const sentence = row.lines && row.sentence ? mask(row.sentence) : "";
  const plain = (row.plain ?? "").trim();
  const ruleSays = Boolean(plain) && !says(plain, sentence);
  const raw = row.reason && row.preview?.kind !== "grant" ? mask(plainWire(row.reason)) : "";
  /* THE REASON ONCE: not where it says what the rule's sentence or What it does already says. */
  const reason = raw && !says(raw, plain) && !says(raw, sentence) ? raw : "";
  const head = "m-0 mt-2 text-meta font-semibold text-fg-dimmer first:mt-1";
  return (
    <Fold label="Details" testId="approval-details" className="mt-1 text-meta" open={open} onOpenChange={onOpenChange}>
      <div className="flex flex-col text-meta text-fg-dim">
        {call ? <><p className={head}>Exact call</p>{call}</> : null}
        {/* The server's sentence for this one call, when the face reads the four lines instead of it: it may quote the call's values, so it is here. */}
        {sentence ? <><p className={head}>What it does</p><p data-testid="approval-sentence" className="m-0"><Shown text={sentence} /></p></> : null}
        <p className={head}>Where</p>
        {where}
        <p className={head}>What each button does</p>
        <ul data-testid="approval-grant" className="m-0 list-none p-0">
          {grantWords(row, plugins).map((words) => <li key={words}>{words}</li>)}
        </ul>
        {ruleSays || reason ? <p className={head}>Rule</p> : null}
        {ruleSays ? rule : null}
        {reason ? <p data-testid="approval-reason" className="m-0 [overflow-wrap:anywhere]"><Shown text={reason} /></p> : null}
        {critic ? <p data-testid="approval-critic" className="m-0 mt-2"><Shown text={mask(`Reviewer: ${critic}`)} /></p> : null}
        {row.rule ? <><p className={head}>Technical</p><p data-testid="approval-rule" className="m-0"><RuleChip rule={row.rule} /></p></> : null}
      </div>
    </Fold>
  );
}
