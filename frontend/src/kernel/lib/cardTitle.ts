/* THE APPROVAL CARD'S FIRST LINE AND ITS LABELLED FIELDS.
 *
 * THE CARD NEVER GUESSES WHAT A CALL DOES. A verb is stated only from a trusted source: for a built-in tool, the tool's own name,
 * which is the gateway's (`gateway/internal/effects/table.go`, a closed list a plugin cannot take); for a plugin tool, the
 * direction the plugin's accepted spec seals for it (`Approval.effect`: read, write or send). A plugin tool with none says
 * "<Plugin>: run <tool>?". Never from an argument's name: `chat_id` does not make a call a send, `destination` does not make it
 * a file write.
 *
 * THE TOOL'S OWN NAME IS ON THE FIRST LINE OF EVERY CARD, so a vague verb ("make a change") always sits beside the word that says
 * which change (`delete_message`).
 *
 * ONE VALUE MAY BE PART OF THE SENTENCE: a plugin write's file, "Filesystem: write gate2-card.txt in /mnt/docs?", because a card
 * says the real action. Its name and folder are spelled as the File field spells them (`lookalike`, then `visible` where the card draws them), the File
 * field holds the whole path beside it, and a write that replaces the whole file says it may replace one already there: the console cannot read
 * the plugin's folder (it is mounted in the plugin's room), so it never claims the file is new.
 *
 * NO OTHER VALUE OF THE CALL IS EVER PART OF THE SENTENCE. The sentence is a verb and a kind of object ("Write a file?"); the target is
 * a labelled field of its own ("File:", "Host:", "To:"), drawn whole in monospace, and a preview of the content a field of its
 * own ("Content:"), so a quote or a "?" inside a value cannot finish the product's sentence for it. Fields are read only for
 * built-in tools, from the argument the gateway's table names for that tool; the exact call stays in the card's box below. */
import type { Approval } from "./approvaltypes";
import { askTitle } from "./askTitle";
import { BUILTINS, type Builtin } from "./builtins";
import { isPathKey, lookalike } from "./lookalike";
import { pluginName, type Named } from "./pluginName";
import { visible } from "./visible";

/** `lines`: the value keeps its line breaks (content). A target (File, Address, To, From) is one line: a newline in it is written out as `\n`,
 *  so it cannot draw a row of its own inside the field. */
export type CardField = { label: string; value: string; lines?: boolean; lookalike?: boolean };
export type CardHead = {
  /** The question, words of the product only. */
  question: string;
  /** The tool's own name, shown beside the question; null when the question already holds it or the card holds no tool call. */
  tool: string | null;
  /** The target and the content, each labelled, from a built-in tool's own arguments. */
  fields: CardField[];
};

/** The kinds of card that hold no tool call, whatever their `tool` column says. */
const NOT_A_CALL = new Set(["plugin_install", "task_run", "task_create", "endpoint"]);

/** What a plugin tool's sealed direction lets the card say, as a verb and a kind of object. */
const DIRECTION: Record<"read" | "write" | "send", string> = {
  read: "read something", write: "change or delete something", send: "send something out",
};

function argumentsOf(row: Approval): Record<string, unknown> {
  try {
    const parsed: unknown = JSON.parse(row.preview?.arguments || "");
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed as Record<string, unknown> : {};
  } catch {
    return {};
  }
}

/** A target field: a letter from another script than its neighbours is spelled out, and the field says so (`lookalike.ts`). */
function target(label: string, value: string, key = ""): CardField {
  const host = label === "Address" || (label === "To" && /^[a-z][a-z0-9+.-]*:\/\//i.test(value));
  const seen = lookalike(value, host, !host && isPathKey(key));
  return seen.flagged ? { label, value: seen.text, lookalike: true } : { label, value };
}

function fieldsOf(row: Approval, spec: Builtin): CardField[] {
  const args = argumentsOf(row);
  const out: CardField[] = [];
  for (const [label, arg] of spec.fields ?? []) {
    const value = args[arg];
    if (typeof value === "string" && value.trim()) out.push(label === "Content" ? { label, value, lines: true } : target(label, value, arg));
  }
  if (row.tool === "memory_write" && row.preview?.path) out.unshift(target("File", row.preview.path, "path"));
  return out;
}

/** Plugin write tools that replace the whole file at their path, by their own name. */
const WHOLE_FILE = new Set(["write_file"]);
/** Letters and digits of any script, and the punctuation a file name commonly holds; never "?", a quote, a colon, a control or two spaces. */
const PLAIN_PATH = /^(?!.* {2})[\p{L}\p{N} ._\-/()+,@~#%&=[\]]+$/u;

/** Arguments that name a second place a write goes to, beyond its `path`: any the gateway reads as a path (`isPathKey`), and the usual names of a move's end. */
const OTHER_PLACE = new Set(["to", "dest", "target", "new_path", "destination"]);

/** A plugin write whose arguments carry a path: the action and its target in the sentence (see the module), or null for any other call. */
function pluginWrite(row: Approval, name: string, bare: string): CardHead | null {
  const args = argumentsOf(row);
  const key = typeof args.path === "string" ? "path" : typeof args.file_path === "string" ? "file_path" : "";
  const path = key ? String(args[key]) : "";
  if (row.effect !== "write" || row.destructive || !path.trim()) return null;
  const file = target("File", path, key);
  const whole = WHOLE_FILE.has(bare);
  const replaces: CardField[] = whole ? [{ label: "If it exists", value: "may replace an existing file" }] : [];
  /* A SECOND PLACE (a move's end, a copy's destination) is never left out of the sentence while the first is named: the card says what any write says,
     with every place in a field of its own. */
  const others = Object.entries(args).filter(([k, v]) => k !== key && typeof v === "string" && v.trim() && (isPathKey(k) || OTHER_PLACE.has(k.toLowerCase())));
  if (others.length) {
    return { question: `${name}: ${DIRECTION.write}?`, tool: bare,
      fields: [file, ...others.map(([k, v]) => target(k === "destination" || OTHER_PLACE.has(k.toLowerCase()) ? "To" : k, String(v), k)), ...replaces] };
  }
  /* THE SENTENCE TAKES ONLY A PLAIN PATH: one a reader sees as written (no lookalike, nothing `visible` would spell out) and that cannot finish the
     product's sentence (no "?", no quote, no run of spaces, short). Any other path is in the File field alone, under "write a file?". */
  if (file.lookalike || visible(path) !== path || !PLAIN_PATH.test(path) || path.length > 160) {
    return { question: `${name}: ${whole ? "write a file" : "change a file"}?`, tool: bare, fields: [file, ...replaces] };
  }
  const cut = file.value.lastIndexOf("/");
  const base = cut >= 0 ? file.value.slice(cut + 1) : file.value;
  const folder = cut > 0 ? file.value.slice(0, cut) : cut === 0 ? "/" : "";
  if (!base) return null;
  const fields: CardField[] = [file, ...replaces];
  if (typeof args.content === "string" && args.content.trim()) fields.push({ label: "Content", value: args.content, lines: true });
  return { question: `${name}: ${whole ? "write" : "change"} ${base}${folder ? ` in ${folder}` : ""}?`, tool: bare, fields };
}

/** The card's first line and fields. A card that holds no tool call (a task, an install, an endpoint) is named as every surface names it (`askTitle`). */
export function cardHead(row: Approval, plugins: readonly Named[] = []): CardHead {
  const tool = row.tool ?? "";
  const wire = /^mcp__([\s\S]+?)__([\s\S]+)$/.exec(tool);
  if (wire) {
    const name = pluginName(row.plugin || wire[1]!, plugins);
    const bare = wire[2]!;
    /* A tool the server labels destructive is said as a delete or an overwrite whatever its direction, and a destructive send says it sends too;
       any other write cannot be told from one, so it says both. */
    const written = pluginWrite(row, name, bare);
    if (written) return written;
    const how = row.effect ? (row.destructive ? (row.effect === "send" ? "send something out and delete or overwrite something" : "delete or overwrite something") : DIRECTION[row.effect]) : null;
    return how ? { question: `${name}: ${how}?`, tool: bare, fields: [] } : { question: `${name}: run ${bare}?`, tool: null, fields: [] };
  }
  if (!NOT_A_CALL.has(row.kind ?? "") && Object.hasOwn(BUILTINS, tool)) {
    const builtin = BUILTINS[tool]!;
    return { question: builtin.ask, tool, fields: fieldsOf(row, builtin) };
  }
  /* A tool call of another name (`Bash`, `spawn`, a setting): no verb the card can vouch for, so it says what it runs. */
  if (tool && !NOT_A_CALL.has(row.kind ?? "")) return { question: `Run ${tool}?`, tool: null, fields: [] };
  return { question: askTitle(row, plugins), tool: null, fields: [] };
}

/** The fields a card draws above its box: not one the box already shows whole, as a line of its own (the guard's `path`, its `content: hello`) or a
 *  string of the call's JSON, so the file and its content are said once. A field the card spells out (a lookalike, a line break, a character
 *  that acts) is drawn whatever the box says: its spelling is what the box does not show. */
export function beyondBox(fields: readonly CardField[], box: string): CardField[] {
  const plain = (value: string) => value.trim() !== "" && !/[\r\n]/.test(value) && visible(value) === value;
  const shown = (value: string) => new RegExp(`(?:^|\\n|: |")${value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?:$|\\n|")`, "u").test(box);
  return fields.filter((field) => field.lookalike || !plain(field.value) || !shown(field.value));
}
