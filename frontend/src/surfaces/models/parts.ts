/* What the Models page's rows share: the chain's health, the roles `GET /models/roles` sends, a
 * provider's listing and `GET /providers`' rows, and two helpers that read a model's name. Lever shapes stay
 * in Settings' parts. */
import type { ChainHealth } from "../../kernel/lib/modelchoice";
import { memberSlug, type WindowFacts } from "../../kernel/lib/words";

export type Member = {
  model: string; available: boolean; answers_now: boolean;
  reason?: string | null; unavailable_until_ms?: number | null; last_ok_ms?: number | null;
  /** Why its last call failed, once its wait is over: it is asked again but is not the one that answers. */
  last_failed?: string | null;
  last_error?: string | null;
  /** How long it usually takes to say its first word, in ms; null when nobody has watched it. */
  typical_ms?: number | null;
  /** The window its turns are held to, who said it, and what is assumed while nobody has; absent for a member on this machine. */
  window?: WindowFacts | null;
};
export type Chain = { chain?: Member[]; answers_now?: string | null; note?: string };

export type Provider = {
  slug: string; name?: string; group: string; base_url?: string | null;
  on_machine?: boolean; needs_key?: boolean; has_key?: boolean;
  endpoint_source?: "approved" | "shipped" | null;
  granted?: { free?: boolean } | null;
  state: "ready" | "needs-key" | "needs-endpoint";
  /** What the provider last said of the key (`model_health`): a call or listing it accepted, or refused. */
  last_auth?: "ok" | "refused" | "unknown";
  /** The owner's last answer to this provider's address card was no, and the address is not allowed now. */
  endpoint_denied?: boolean;
  /** Set when every try of its own models last failed for the provider's own reason (a 502 on every turn): the key is fine and the provider is not answering. */
  trouble?: { reason: string; said?: string | null } | null;
  /** Hints for a preset's sheet, never an endpoint: the URL to type, and the model to put first in the chain. */
  suggest_base_url?: string | null; suggest_chain_head?: string | null;
  /** The preset this row's endpoint really is (a Custom row on FreeLLMAPI's host and port). */
  known_as?: string | null;
  /** Whether the vault's proxy carries the address the owner saved for it (`hostd/egress.py`); null or absent when none was saved or the vault could not say. */
  proxy_listed?: boolean | null;
};
export type Providers = { providers?: Provider[] };

/** Enrolled: it can answer now, or it holds a key or an approved host the owner gave it. */
export const isHeld = (p: Provider) => p.state === "ready" || Boolean(p.has_key) || p.endpoint_source === "approved";

/** What kind of endpoint it is, from the catalog's own fields. */
export const kindWord = (p: Provider) => (p.on_machine ? "On this machine" : p.group === "custom" ? "OpenAI-compatible" : "API key");

/** One row of `GET /models/roles`. `choices` are the models an enrolled provider lists now; `auto_means` is what the role answers with
 *  while the owner has set nothing ("" when set, or for a role with no `auto`). */
export type Role = {
  role: "chat" | "background" | "reader" | "utility" | "summariser"; key: string; value: unknown; choices: string[];
  auto_means: string; editable: boolean; reason?: string;
};

/** `GET /providers/{slug}/models`: what the endpoint itself says it can run. */
export type Listing = { models?: { id: string; window?: WindowFacts }[] };


/** A 403 whose body names the host (`core/inference/refusal.py`, `about_the_host`): the endpoint refused the address this machine reached it as, and another key would change nothing. */
const NAMES_THE_HOST = /\bhost\b[^\n]{0,120}?\bnot (?:allowed|permitted|trusted)|invalid host|disallowed ?host|only answers? to localhost/i;
export const hostRefused = (error: string | null | undefined): boolean => /^the provider answered 403\b/.test(error ?? "") && NAMES_THE_HOST.test(error ?? "");

/** The sentence a JSON body holds in `detail`, `message` or `error` (an array holds the body in its first row), or "". */
function sentenceOf(body: unknown): string {
  const found = Array.isArray(body) ? body[0] : body;
  if (!found || typeof found !== "object") return "";
  const { detail, message, error } = found as Record<string, unknown>;
  return [detail, message, typeof error === "string" ? error : (error as { message?: unknown } | null)?.message].find((v): v is string => typeof v === "string") ?? "";
}

const ESCAPES: Record<string, string> = { n: "\n", t: "\t", r: "\r", b: "\b", f: "\f" };

/** The inside of a JSON string with its escapes undone; an escape it does not know is read as the character after the backslash. */
function unescaped(inside: string): string {
  return inside.replace(/\\(?:u([0-9a-fA-F]{4})|([\s\S]))/g, (_all, hex?: string, ch?: string) => (hex ? String.fromCharCode(parseInt(hex, 16)) : (ESCAPES[ch ?? ""] ?? ch ?? "")));
}

/** THE ENDPOINT'S OWN MESSAGE in "the provider answered 403: <body>": the sentence its JSON body holds (a body cut before it closed still gives its `message`), else the body's first line,
 *  cut at a word; "" for a body that holds none. Quoted as the endpoint's words, never as this product's, and drawn as plain text (`Shown`). */
export function endpointSaid(error: string, limit = 160): string {
  const body = /^the provider answered \d{3}:\s*([\s\S]*)$/.exec(error)?.[1]?.trim() ?? "";
  let said = body;
  if (/^[{[]/.test(body)) {
    try {
      said = sentenceOf(JSON.parse(body));
    } catch {
      /* A body cut at the error cap, or not valid JSON: the text of the first detail/message/error string, closed or not, unescaped without a parser that can throw. */
      const cut = /"(?:detail|message|error)"\s*:\s*"((?:[^"\\]|\\[\s\S])*)/.exec(body)?.[1];
      said = cut ? unescaped(cut) : "";
    }
  }
  const line = said.split("\n").find((l) => l.trim())?.replace(/\s+/g, " ").trim() ?? "";
  if (line.length <= limit) return line;
  const room = line.slice(0, limit);
  const at = room.lastIndexOf(" ");
  return `${(at > 0 ? room.slice(0, at) : room).replace(/[\s,;:.\-–—]+$/, "")}…`;
}

/** WHY A LISTING FAILED, IN ONE PLAIN SENTENCE: the server's own sentence where it wrote one. A listing the endpoint refused for want of a key
 *  ("the provider answered 403: {…none is enrolled…}") says to add the key; one the endpoint refused for this machine's host says that; any other answer that carries the
 *  endpoint's own body says its status and quotes the endpoint's first line as its words. `denied` is an address the owner did not allow. */
export function listingWords(error: string, waiting = false, denied = false): string {
  /* AN ADDRESS WAITING ON ITS CARD is not a failure: the listing is refused until the owner taps, and the row's card is drawn just under this. */
  if (waiting) return "Waiting for your OK on its address card below. It lists its models once you allow it.";
  if (/has no endpoint/i.test(error)) return denied ? "Its address was not allowed. Press Edit to ask for it again." : "It has no address yet. Press Edit and type its address.";
  if (/none is enrolled|needs a key/i.test(error)) return "It needs an API key before it can list its models. Press Edit and paste the key.";
  /* Only the provider's own answer passed through ("the provider answered 403: <its body>") or a body in braces is reworded; a sentence of ours is kept whole. */
  const answered = /^the provider answered (\d{3})/.exec(error)?.[1];
  if (/[{}]/.test(error) || answered) {
    const said = endpointSaid(error);
    /* ONE FULL STOP, never two: what it said may already end in one, and then the quote closes the sentence. */
    const quote = said ? ` It said: \u201c${said}\u201d${/[.!?\u2026]$/.test(said) ? "" : "."}` : "";
    if (hostRefused(error)) return `The endpoint refused this machine (403).${quote} If it only answers to localhost, give it an API key and paste it under Edit.`;
    if (answered === "401" || answered === "403") return `It refused the request (${answered}).${quote} Check the key under Edit.`;
    return answered ? `It answered with an error (${answered}) when asked which models it has.${quote}` : "It answered with an error when asked which models it has.";
  }
  return error;
}

/** THE VAULT'S PROXY REFUSED THE ENDPOINT (`core/inference/proxy_refusal.sentence`): the host and port it names, or null for any other failure. */
export function proxyRefused(error: string | null | undefined): { host: string; port: number } | null {
  const found = /^The vault's proxy refused \[?([^\]\s]+?)\]?:(\d+):/.exec(error ?? "");
  return found?.[1] && found[2] ? { host: found[1], port: Number(found[2]) } : null;
}

/** A lever's help sentence cut to its first clause, which is all the page says inline: the registry's
 *  sentences are paragraphs, and the full text stays on the line as its title. A stop needs
 *  whitespace after it, so `qwen2.5:14b` is not a clause end. */
export function firstClause(help: string): string {
  return help.split(/[.:;](?:\s|$)/)[0]?.trim() ?? "";
}

export { memberSlug, providerWord, standing, troubleWords, windowWords } from "../../kernel/lib/words";
export type { WindowFacts } from "../../kernel/lib/words";

/** The page's first line: which model answers chat now (`answers_now` of `GET /models/chain`, which skips a model that is cooling or refused, so a backup that is answering is the one named),
 *  and that every other model on the page is a fallback or a helper. Three states that read alike are kept apart: no chain (nobody to ask yet, so choose one), a chain whose members all cannot
 *  answer now (the Main model section says why), and a read that has not come or failed, where the line says what the page is for and names no one. */
export function leadLine(chain?: ChainHealth | null): string {
  const providers = "Providers: API keys, FreeLLMAPI, Ollama or a custom endpoint.";
  if (!chain || !Array.isArray(chain.chain)) return `Which model does each job, and where your words go. ${providers}`;
  const rest = "the other models are fallbacks and helpers.";
  if (!chain.chain.length) return `No model answers your chat yet, so choose one below; ${rest} ${providers}`;
  if (!chain.answers_now) return `No model can answer your chat right now; the Main model section says why; ${rest} ${providers}`;
  return `${chain.answers_now_label || memberSlug(chain.answers_now)[1]} answers your chat; ${rest} ${providers}`;
}

/** Said once where "auto" first appears on the page (the offers and the table below it): a job nobody set is not left empty. What answers it is the job's own default (some use your chat
 *  model, some a model on this machine), so the line does not say whose: the Why column names the model, or says why none can. */
export const AUTO_LINE = "Auto means you have not set that job, so its default answers. The Why column says which model, or why none can.";
