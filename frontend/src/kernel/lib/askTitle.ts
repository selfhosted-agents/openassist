/* What a card asks, as a title in plain words: the one place a card is named, so Today, the queue, the decided list and the card itself
 * cannot give one card two names. The server's own sentence comes first. A card that has none is named by what it is, and only a card
 * that is a call to a tool is named by the tool: an install, a task or an endpoint holds a column of the same shape (`tool: "plugin"`,
 * `tool: "task"`), and a title of that one word says nothing. */
import type { Approval } from "./approvaltypes";
import { BUILTINS } from "./builtins";
import { cardHeadline } from "./cardframe";
import { pluginName, shortTool, type Named } from "./pluginName";
import { privateTitle } from "../shell/words";

/** The kinds a card has (`approval_kind.KINDS`), as a card's own meta line says them. */
export const KIND_WORDS: Record<string, string> = {
  plugin_tool: "a connector's tool call", plugin_install: "a connector install", task_run: "a task start", task_create: "a task switch-on",
  endpoint: "a model endpoint", model_delete: "a model removal", private_data: "a private-data call", other: "another held call",
};

/** A task's key as words: `list_my_open_tasks` is "List my open tasks". */
const taskWords = (name: string): string => {
  const words = name.replace(/^(.*[a-z])_(\d{1,2})$/, "$1 ($2)").replace(/_/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : name;
};

/** The sentence a call the guard could not read gets: "Uses search issues on state:open repo:x — this machine can't tell what it does." A machine admitting it is confused is not a title. */
const MACHINE = /this machine can't tell what it does|^Uses\b/;

const clip = (text: string, keep: "head" | "tail", max = 80): string =>
  text.length <= max ? text : keep === "tail" ? `…${text.slice(text.length - max + 1)}` : `${text.slice(0, max - 1)}…`;

/** The safety check's own admission for a call it could not read, kept as the line under a plain headline: the headline names what the plugin says the call is, and this says that the guard could
 *  not check it, so the plain question is never the only thing said. */
export const UNCLEAR_LINE = "This machine can't tell what it does, so it asks first.";

/** The line to draw under a card's headline: `UNCLEAR_LINE` when the guard's sentence for the call is its admission (and so the headline is the plain question built from the tool's own name), else null. */
export function unclearLine(row: Approval, plain = ""): string | null {
  const said = (row.sentence ?? "").trim() || plain.trim();
  return said && MACHINE.test(said) && row.tool ? UNCLEAR_LINE : null;
}

/** A plain question for a plugin's tool call, from the tool's own name and the first row of its call: `search_issues` on GitHub for `state:open repo:x` is
 *  "Search issues on GitHub: state:open repo:x?". A tool named by a verb reads as that verb; nothing is invented that the call did not say. Null where there is no tool to name. */
export function plainQuestion(row: Approval, plugins: readonly Named[] = []): string | null {
  const tool = row.tool ?? "";
  const words = tool.split("__").pop()!.split(/[_\-\s]+/).filter(Boolean);
  if (!words.length) return null;
  const phrase = words.join(" ");
  /* A BUILT-IN TOOL IS ASKED AS ITS CARD ASKS IT (`builtins.ts`): "Memory edit head?" was its name with a question mark, which says nothing. */
  const builtin = !tool.startsWith("mcp__") && Object.hasOwn(BUILTINS, tool) ? BUILTINS[tool]!.ask.replace(/\?$/, "") : null;
  const verb = builtin ?? phrase.charAt(0).toUpperCase() + phrase.slice(1);
  const plugin = row.plugin ? pluginName(row.plugin, plugins) : "";
  const first = cardHeadline(row.preview?.action || row.input_digest || "", tool).trim();
  const target = first && !first.startsWith(`${tool}(`) ? clip(first, first.startsWith("/") ? "tail" : "head") : "";
  return `${verb}${plugin ? ` on ${plugin}` : ""}${target ? `: ${target}` : ""}?`;
}

/** The sentence a card leads with when it reads as a person would say it, else a plain question built from the call itself. */
export function readableSentence(row: Approval, plugins: readonly Named[] = [], plain = ""): string {
  const said = (row.sentence ?? "").trim() || plain.trim();
  return said && MACHINE.test(said) && row.tool ? plainQuestion(row, plugins) ?? said : said;
}

/** A card's title. `plain` lets a caller that holds the rule's own sentence put it before the kind's words. */
export function askTitle(row: Approval, plugins: readonly Named[] = [], plain = ""): string {
  if (row.kind === "private_data" || row.rule === "private-data") return privateTitle(row);
  const said = readableSentence(row, plugins, plain);
  if (said) return said;
  const plugin = row.plugin ? pluginName(row.plugin, plugins) : "";
  switch (row.kind) {
    case "plugin_install": return row.rule === "PLUGIN:update" ? (plugin ? `Update ${plugin}` : "Update a connector") : plugin ? `Install ${plugin}` : "Install a connector";
    case "task_run": return row.run_title ? `Start ${row.run_title}` : "Start a task";
    case "task_create": return row.task ? `Turn on the task “${taskWords(row.task)}”` : "Turn on a task";
    case "endpoint": return "Add a model endpoint";
    case "model_delete": return "Remove a model";
    default: return row.tool ? shortTool(row.tool, row.plugin) : KIND_WORDS[row.kind ?? ""] || "A held call";
  }
}
