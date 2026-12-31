/* An answer as it arrives: the same Markdown the settled answer is drawn with, so a fenced block is a code block from its opening line and the owner never reads a literal ```
 * that turns into a box when the turn ends (the text used to be drawn raw while it streamed, and re-drawn as Markdown on the last frame, so every code block and every
 * **bold** word jumped under the reader's eyes).
 *
 * An unclosed fence is a code block to the end of what has come, which is what `Markdown` does at the end of its text. The only thing held back is a run of one or two backticks
 * that ends the text alone on its line: the fence that is still being typed, or the end of one. Everything else is drawn as it came, bar the model's own markup (`unmarked`). */
import { memo } from "react";

import { Markdown } from "../../kernel/ui/Markdown";

/** The text without a fence marker that is not a fence yet. */
export const settle = (text: string): string => text.replace(/(^|\n)`{1,2}$/, "$1");

/** A reasoning, transcript or wrapper tag (`</StructuredOutput>`), or a chat template's token: what `core/runs/markup.py` takes out of the settled answer. */
const TAG = /<\/?(?:[\w.-]+:)?(?:reasoning_scratchpad|structured_?output|reasoning|thinking|thought|reason|think)(?=[\s/>])[^<>\n]*>|<\/m\d*\s*>|<m\d*\s+role\s*=\s*["']?[a-z_]+["']?\s*>|<\|[a-z][\w.-]*\|>/gi;
/** A line that writes a call or its result out as text, the way a flattened transcript shows them to the model. */
const STEP_LINE = /^\s*(?:(?:tool_call|function_call|tool_result|tool_response|function_result)\s*:\s*[{[]|\[TOOL_CALLS\])/i;
const FENCE_LINE = /^[ \t>]*`{3,}/;
const CODE_SPAN = /(`+[^`]*`+)/;

/** Live words without the model's own markup: its stray tags, and the lines that write a step out, so `</m>` is not read until the settled answer replaces it. The server's
 *  answer is the cleaned one (with its notice); this only keeps the live view from showing what that answer will not. Code, fenced or inline, is left as written. */
export function unmarked(text: string): string {
  if (!/<|tool_|function_|\[TOOL_CALLS\]/i.test(text)) return text;
  let fenced = false;
  return text.split("\n").flatMap((line) => {
    if (FENCE_LINE.test(line)) { fenced = !fenced; return [line]; }
    if (fenced) return [line];
    if (STEP_LINE.test(line)) return [];
    const bare = line.split(CODE_SPAN).map((part, at) => (at % 2 ? part : part.replace(TAG, ""))).join("");
    return bare.trim() || !line.trim() ? [bare] : [];
  }).join("\n");
}

export const Streaming = memo(function Streaming({ text, live }: { text: string; live: boolean }) {
  return (
    <div className={`answer-type${live ? " writing-md" : ""}`} data-testid="answering">
      <Markdown source={settle(unmarked(text))} breaks />
    </div>
  );
});
