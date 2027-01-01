/* The model step's second half: once a provider answers, which of its models chats (`GET /providers/{slug}/models`), and one short test message to it
 * (`POST /providers/{slug}/test`, the same probe Models' Test makes) whose reply, or plain error and what to do, is shown before the steps go on, and a second ask
 * (the same route with `tools`) whether the model returns a call when offered one tool that does nothing: one that only chats is told so. The flow and the writes are
 * `Welcome`'s; this is the body and the words. */
import { useState } from "react";

import { ApiError } from "../../kernel/lib/api";
import { memberSlug, providerWord } from "../../kernel/lib/words";
import { errorText } from "../../kernel/ui/feedback";
import { Field } from "../../kernel/ui/Field";
import { Icon } from "../../kernel/ui/Icon";
import { Fold } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import type { Provider } from "./Steps";

/** An error as a person reads it: one plain line, and the server's own sentence kept under Details. `unreachable`: nothing answered at all. `fixed`: the line
 *  is the server's own and already says what to do, so no generic advice follows it. */
export type Plain = { line: string; details?: string; unreachable?: boolean; fixed?: boolean };

/** The catalog's slug for Ollama on this machine (`core/config/roles.LOCAL_PROVIDER_SLUG`): the one provider the step finds rather than sets up. */
export const OLLAMA_SLUG = "ollama-local";

/** The code the console answers a listing with when Ollama on this machine could not be reached (`core/inference/ollama_reach.CODE`): its sentence is the
 *  doctor's fix, shown whole. */
export const OLLAMA_UNREACHABLE = "ollama_unreachable";

/** The code the console answers the test with when the provider itself refused (`core/api/v1/providers.py`): its sentence may be the provider's own words. */
export const PROVIDER_REFUSED = "provider_refused";

/** How long `api()` waits for any call (`kernel/lib/api.ts`), so the step promises no longer wait than it makes. */
const WAIT_S = 20;

/** The server's sentence translated into plain words: the known refusals each get a line of their own, and anything else is a short generic line with the sentence
 *  under Details. A sentence of the step's own (an `Error` that is not the server's) is plain already and is shown as it is. */
export function plainError(e: unknown, p?: Provider): Plain {
  const raw = errorText(e);
  if (!(e instanceof ApiError)) return { line: raw };
  const who = p ? providerWord(p) : "The provider";
  const status = e.status;
  const with_ = (line: string): Plain => ({ line, details: raw });
  if (e.code === OLLAMA_UNREACHABLE) return { line: raw, unreachable: true, fixed: true };
  /* THE PART THAT FAILED IS NAMED, NEVER THE MODEL: the vault's proxy is down or refuses the host (`core/inference/proxy_refusal.py`, whose sentence says the fix), or the vault itself is not
     running (`core/clients/hostd.py`). Each comes as a 503, which reads below as the provider not being reached. */
  if (/^The vault's proxy /.test(raw)) return { line: raw, fixed: true };
  if (/vault service \(hostd\)/i.test(raw)) return { ...with_("OpenAssist's vault is not running, so no model was asked. Run ./install.sh doctor on the computer OpenAssist runs on."), fixed: true };
  const refused = passwordRefusal(e);
  if (refused) return refused;
  if (/pricebook|no price|not priced|unpriced/i.test(raw)) return with_("OpenAssist has no price for this model, so it will not call it. Choose another model.");
  if (/budget/i.test(raw)) return with_("Today's spending limit is reached, so it will not call a model that costs money.");
  if (status === 0 || /timed out|timeout/i.test(raw)) return with_(`${who} did not answer within ${WAIT_S} seconds. A model can be slow the first time it loads, so try again in a moment.`);
  if (/could not be reached|unreachable|not reachable|connection refused|is not running/i.test(raw) || status === 503) return { ...with_(`${who} could not be reached.`), unreachable: true };
  if (status === 401 || status === 403 || /\b40[13]\b|invalid api key|unauthori[sz]ed|\bkey\b.*\brefused\b|refused.*\bkey\b/i.test(raw)) return with_(`${who} did not accept the key.`);
  if (/rate.?limit|\b429\b|too many requests/i.test(raw)) return with_(`${who} is busy right now (too many requests).`);
  if (status === 404 || /not found|no such model|does not exist|lists no model/i.test(raw)) return with_(`${who} does not have this model.`);
  /* THE PROVIDER'S OWN WORDS ARE NEVER THE LINE: the test forwards a provider's refusal coded `provider_refused` (`core/api/v1/providers.py`), whose text may be the
     provider's body, so the line is this step's own and those words stay under Details. */
  if (e.code === PROVIDER_REFUSED) return with_(`${who} refused the test message.`);
  /* THE SERVER'S OWN REFUSAL OF WHAT WAS TYPED IS THE LINE: any other 400 or 422 is a sentence this product wrote that names the fix ("inside OpenAssist, localhost is the
     container…"), so it is shown whole, not folded under a generic line. A sentence that is JSON or a status dump is not one, and keeps the short line. */
  if ((status === 400 || status === 422) && raw && !/[{}]|^HTTP \d+$/.test(raw)) return { line: `${raw.charAt(0).toUpperCase()}${raw.slice(1)}`, fixed: true };
  return with_("Something went wrong.");
}

/** A save the password gate refused, in its own sentence and never as the provider's fault: none given, the wrong one, or too many
 *  wrong ones (the server's sentence says how long to wait). Null for any other error. */
export function passwordRefusal(e: unknown): Plain | null {
  if (!(e instanceof ApiError)) return null;
  if (e.code === "presence_required") return { line: "Not saved: this needs your account password, and none was typed. Press the button again to type it.", fixed: true };
  if (e.code === "wrong_password") return { line: "Not saved: that is not your account password. Press the button again to retry.", fixed: true };
  if (e.code === "rate_limited" && /password/i.test(errorText(e))) return { line: `Not saved. ${errorText(e)}`, fixed: true };
  return null;
}

/** Two addresses are one when they differ only by a trailing slash, which the server strips (`hoststore.normalise_base_url`). */
export const sameAddress = (a: string, b: string | null | undefined): boolean => a.trim().replace(/\/+$/, "") === (b ?? "").trim().replace(/\/+$/, "");

/** A chat model as a person says it: the model, and the provider it runs on by name ("qwen2.5:7b-instruct on Ollama on this machine"), never the internal `slug/model`. */
export function modelWords(member: string, rows: Provider[]): string {
  const [slug, model] = memberSlug(member);
  const p = rows.find((r) => r.slug === slug);
  return p ? `${model} on ${providerWord(p)}` : model || member;
}

/** The plain line, and the server's own words folded under Details. */
export function PlainError({ error, after = "" }: { error: Plain; after?: string }) {
  return (
    <div role="alert" className="m-0 text-body text-stop">
      {/* THROUGH SHOWN, like the Details below: the line can be a server's sentence that carries an endpoint's own plain-text body (a 400 from the test), so an invisible or
          bidi character in it is written out, never drawn raw. */}
      <p className="m-0"><Shown text={`${error.line}${after ? ` ${after}` : ""}`} /></p>
      {error.details ? (
        <Fold label="Details" className="mt-1"><p className="m-0 mt-1 break-words font-mono text-meta text-fg-dim"><Shown text={error.details} /></p></Fold>
      ) : null}
    </div>
  );
}

/** Names that are not chat models: embedders, speech, images and rerankers. A provider lists them beside its chat models, and none of them can answer a message. */
const NOT_CHAT = /embed|nomic|bge-|minilm|rerank|whisper|tts|dall-e|image|moderation|guard/i;

/** The models the step offers: those that can chat (an embedding model is not one). When every name looks like something else, all of them, so a
 *  name this guesses wrong is never out of reach; the pick is kept whatever it is. Models lists every model a provider has. */
export function chatModels(ids: string[], keep: string | readonly string[] = ""): string[] {
  const kept = typeof keep === "string" ? [keep] : keep;
  const chat = ids.filter((id) => kept.includes(id) || !NOT_CHAT.test(id));
  return chat.length ? chat : ids;
}

/** The model the step suggests first: the provider's own suggestion when it lists it, else the chat model already in use on it, else the first that can chat. The person sees it
 *  chosen in the list and confirms it with the test; nothing is written until then. */
export function suggestModel(ids: string[], provider: Pick<Provider, "suggest_chain_head"> | undefined, inUse?: string): string {
  const head = provider?.suggest_chain_head;
  if (head && ids.includes(head)) return head;
  if (inUse && ids.includes(inUse)) return inUse;
  return ids.find((id) => !NOT_CHAT.test(id)) ?? ids[0] ?? "";
}

/** THE MODEL THE STEP NAMES FOR OLLAMA when none can use tools: the one the first-run guide's "create hello.txt" raised its card on (`docs/get-started/first-run.md`). The 7B beside it printed the command as text. */
export const TOOL_MODEL = "qwen2.5:14b-instruct";
const PULL_TOOL_MODEL = `ollama pull ${TOOL_MODEL}`;

/** The parameter count a model's tag carries, as the list says it beside the name ("14B" for `qwen2.5:14b-instruct`); nothing when the tag carries none. */
export function sizeOf(id: string): string {
  const found = /(?:^|[:\-_\s])(\d+(?:\.\d+)?)([bm])(?![a-z0-9])/i.exec(id);
  return found ? `${found[1]}${found[2]!.toUpperCase()}` : "";
}

/** What the tool test found when it came back with no call: the model chats and nothing more, so it cannot make a file, run a command or use a plugin. */
export function noToolsLine(p: Pick<Provider, "on_machine" | "group">): string {
  const local = p.on_machine || p.group === "local";
  return `This model chats, but cannot use tools, so it cannot create files, run commands or use connectors. Choose another model${local ? ` (for Ollama: ${PULL_TOOL_MODEL})` : ""}, or keep this one for chat only.`;
}

/** The tool test's result, said in the test line before "Chat is ready.": a chat works without tools, so the two are never one answer. */
export const toolTest = (tools: boolean | null | undefined): string =>
  tools === true ? "The tool test passed." : tools === false ? "The tool test failed." : "The tool test could not be run.";

/** What to do when the test message failed, in one sentence that fits the kind of provider. */
export function whatToDo(p: Provider): string {
  if (p.on_machine || p.group === "local") return "Check that it is running on this computer and has this model, then try again, or choose another model.";
  if (p.group === "custom") return "Check the address and that the service is running, then try again.";
  return "Check that the key is right and the account has credit, then try again, or choose another model.";
}

export type Trying =
  | { at: "idle" }
  | { at: "asking" }
  /* `short`: it answered, and Ollama holds it with too small a window for a chat turn: the refusal's own fix, said before the chat refuses (`window.daemon_is_short`). */
  | { at: "answered"; reply: string; model: string; short?: string | null;
      /** The tool test (`POST /providers/{slug}/test` with `tools`): true when the model returned a call to the tool it was offered, false when it answered in words or its server turned tools down, null or absent when it could not be asked. */
      tools?: boolean | null }
  | { at: "failed"; why: Plain };

export function Trial({ provider, ids, listing, model, setModel, trying }: {
  provider: Provider; ids: string[] | null; listing: Plain | null; model: string; setModel: (id: string) => void; trying: Trying;
}) {
  /* THE MODEL THE STEP CHOSE FOR THIS LISTING stays offered once another is picked: kept beside the pick, it dropped out of the list the moment
     the person chose something else, and could not be chosen back. Taken again with each new listing. */
  const [first, setFirst] = useState<{ ids: string[] | null; model: string }>({ ids, model });
  if (first.ids !== ids) setFirst({ ids, model });
  if (listing) {
    return <PlainError error={listing} after={listing.fixed ? "" : whatToDo(provider)} />;
  }
  if (ids === null) return <p role="status" className="m-0 text-center text-body text-fg-dim">Asking it which models it has…</p>;
  if (!ids.length) {
    return <p role="alert" className="m-0 text-center text-body text-stop">{provider.on_machine || provider.group === "local"
      ? `It has no models yet, and OpenAssist does not download one. Pull one that can use tools first (for Ollama: ${PULL_TOOL_MODEL}, about 9 GB), then press Check again.`
      : "It lists no models. Check the account, then press Check again."}</p>;
  }
  const offered = chatModels(ids, [first.ids === ids ? first.model : model, model]);
  return (
    <div className="flex flex-col gap-3" data-testid="trial">
      {provider.slug === OLLAMA_SLUG ? (
        <p data-testid="found-ollama" className="m-0 text-body text-fg-dim">
          {`Found Ollama running on this machine, with ${ids.length} model${ids.length === 1 ? "" : "s"} already pulled. OpenAssist did not start it or load a model.`}
        </p>
      ) : null}
      {offered.length > 1 ? (
        <Field as="select" label="Model" mono value={model} onChange={(e) => setModel(e.target.value)}
          hint="This model answers your chats. You can change it, or add a backup, in Models later.">
          {offered.map((id) => <option key={id} value={id}>{sizeOf(id) ? `${id} · ${sizeOf(id)}` : id}</option>)}
        </Field>
      ) : (
        <p className="m-0 text-body text-fg-dim">Model: <span className="font-mono text-fg"><Shown text={model} /></span></p>
      )}
      {trying.at === "idle" ? <p className="m-0 text-body text-fg-dim">Next, it sends this model one short test message and offers it one tool that does nothing, so you know chat works and whether it can use tools.</p> : null}
      {trying.at === "asking" ? (
        <p role="status" className="m-0 text-body text-fg-dim">
          {`Sending a test message to ${model}… It waits up to ${WAIT_S} seconds.`}
        </p>
      ) : null}
      {trying.at === "answered" ? (
        <div role="status" data-testid="test-reply" className="flex items-start gap-2.5 rounded-m bg-surface-2 px-3.5 py-3">
          <span aria-hidden="true" className="mt-0.5 text-here"><Icon name="check" size={14} /></span>
          <p className="m-0 text-body text-fg">
            {`${trying.model} answered: `}<q className="text-fg-dim"><Shown text={trying.reply || "(an empty reply)"} /></q>{` ${toolTest(trying.tools)}`}{trying.short ? "" : " Chat is ready."}
          </p>
        </div>
      ) : null}
      {trying.at === "answered" && trying.tools === false ? (
        <p role="note" data-testid="no-tools" className="m-0 text-body text-signal">{noToolsLine(provider)}</p>
      ) : null}
      {trying.at === "answered" && trying.short ? (
        <p role="alert" data-testid="window-short" className="m-0 text-body text-stop">{`But a chat message would be refused, so chat is not ready yet. ${trying.short}`}</p>
      ) : null}
      {trying.at === "failed" ? (
        <PlainError error={trying.why} after={trying.why.fixed ? "" : whatToDo(provider)} />
      ) : null}
    </div>
  );
}
