/* A small, deliberately incomplete markdown renderer.
 *
 * Model output, briefing bodies and note text are untrusted data. React escapes text children
 * by construction, so the way that guarantee is thrown away is a single attribute
 * (`dangerouslySetInnerHTML`) and this file does not use it: every construct below becomes an
 * element, never a string of markup, so a `<script>` typed into a note is text on screen
 * rather than an element in the tree.
 *
 * The one hole React cannot close for us is a link URL. `[text](url)` hands the renderer a URL
 * it did not choose, and a scheme that reaches an `href` unfiltered turns inert text into an
 * action the moment someone clicks it, so `safeHref()` is an allow-list and
 * frontend/tests/markdown-xss.test.tsx is the list of disguises it has to survive.
 *
 * Supports exactly: ATX headings, paragraphs, fenced code (never inline-parsed), inline code,
 * bold/italic, lists (nested by indentation, `MAX_LIST_DEPTH` deep), links (http/https and our own
 * routes), tables, blockquotes, hr. Nothing else: an unrecognised construct falls through to plain
 * paragraph text rather than throwing, because this renders inside other views and a renderer that
 * throws on a stray character takes the whole screen down with it.
 */
import type { ComponentType, ReactNode } from "react";
import { Link } from "react-router-dom";

/** A view may hand `Markdown` renderers for named fence info strings (` ```chart `). The body
 *  reaches the component as an opaque string, still never inline-parsed and still untrusted;
 *  the component owns its own "this failed to parse" fallback. A prop rather than an import so
 *  this file stays dependency-free: the XSS suite in frontend/tests/markdown-xss.test.tsx
 *  drives it with nothing around it but React and the router. */
export type FenceRenderers = Record<string, ComponentType<{ body: string }>>;

const FENCE = /^(`{3,})\s*([^`\n]*)$/;
const HEADING = /^(#{1,6})\s+(.*)$/;
/** A list item at any indentation: the indentation, the marker (`-`, `*`, `+`, or `12.`) and the words. The indentation is what nests one list in
 *  another (`  - b` under `- a`), as a model writes a tool list grouped by plugin; at column 0 only, the nested items read as raw "- …" lines. */
const LIST_ITEM = /^([ \t]*)([-*+]|\d+\.)\s+(.*)$/;
/** How deep lists nest before what is deeper is drawn as the words of the item above it: each level is a call of `blocks`, and a line of ten
 *  thousand spaces must not be ten thousand of them. */
const MAX_LIST_DEPTH = 8;
const BULLETS = ["list-disc", "list-[circle]", "list-[square]"];
/* `_` makes italics only at a word's edge, as CommonMark has it: `read_text_file` and `mcp__filesystem__read_text_file` are names, not `text` in italics with the
 * underscores gone. Neither side of the pair may touch a letter, a digit or another `_`. Nor do the stars of `5*3 and 4*2`, `x**2 + y**2` or `logs/*.log and tmp/*.bak`
 * mark anything: dropped, they change what was said. */
const INLINE =
  /(`+)([\s\S]+?)\1|\[([^\]]*)\]\(([^)]*)\)|(?<!\w)\*\*(?=\S)([\s\S]+?)\*\*|(?<![\w/*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?!\*|\.?\w)|(?<![A-Za-z0-9_])_([^_\n]+?)_(?![A-Za-z0-9_])|\[Source ([1-9]\d{0,2})\](?!\()|\[\/Source [1-9]\d{0,2}\]/g;

/** A `[n]` mark in an answer: `Markdown` draws it as whatever the caller's `cite` returns for that
 *  number, or leaves the text as written when `cite` returns null. The renderer never decides what
 *  a number means (a chip is a claim about a source, and only the caller knows its sources), and a
 *  mark is only ever a 1 to 3 digit number with no leading zero, never followed by `(`, which would
 *  make it a link. Without a `cite` the pattern is not even in the regex, so every other reader of
 *  this file draws `[1]` as the text it is. */
export type Cite = (n: number, key: string) => ReactNode | null | typeof NO_SOURCE;

/** What a `cite` answers for a mark whose number the caller READ THE SOURCES OF and found none for: the mark is dropped, with the space before it, rather than left as
 *  a bare "[1]" pointing at nothing. `null` stays "do not know yet": the sources are still being read, or could not be, and the text stays as written. */
export const NO_SOURCE = Symbol("no-source");

const INLINE_CITES = new RegExp(INLINE.source + "|\\[([1-9]\\d{0,2})\\](?!\\()", "g");

/** The loop's own words for a source (`[Source 2]`) are never drawn as written. They are the chip when the caller has that source,
 *  and nothing when it has not: a model that copies the label into its answer, or invents a number, would otherwise leave the
 *  owner reading a pointer to a source that does not exist. A bare `[2]` is different (it may be an index) and stays as written. */

const LINK_CLASS = "text-fg underline underline-offset-2";
const CODE_CLASS = "font-mono text-[0.9em] bg-surface-2 px-1 py-0.5 rounded-sm";

const HEADING_TAGS = ["h1", "h2", "h3", "h4", "h5", "h6"] as const;
const HEADING_CLASS = [
  "font-mono text-base text-fg tracking-tight mt-4 mb-2 first:mt-0",
  "font-mono text-sm text-fg tracking-tight mt-4 mb-1.5 first:mt-0",
  "font-mono text-sm text-fg-dim tracking-tight mt-3 mb-1 first:mt-0",
  "font-mono text-xs uppercase tracking-[0.12em] text-fg-dimmer mt-3 mb-1 first:mt-0",
  "font-mono text-xs uppercase tracking-[0.12em] text-fg-dimmer mt-3 mb-1 first:mt-0",
  "font-mono text-xs uppercase tracking-[0.12em] text-fg-dimmer mt-3 mb-1 first:mt-0",
];

/** http(s) or one of our own `#/` routes. Anything else (`javascript:`, `data:`, and the
 *  mixed-case or whitespace-padded variants of either) returns null and the caller renders
 *  plain text. The leading `^` anchor is the whole defence against padding: " javascript:x"
 *  starts with a space, not "h" or "#/", so it never matches.
 *
 *  A `#/` route is an ALLOW-LIST, not a deny-list: `#//evil.com` was refused and `#/\evil.com`
 *  was not, and a browser reads `/\` as `//`, so a plain click replaced the console tab with
 *  another site. `ROUTE` takes only the characters a route of ours is written in, and never a
 *  `/` or `\` straight after the `#/`, so the path cannot name a host. */
const ROUTE = /^#\/(?![/\\])[A-Za-z0-9\-._~/%?=&]*$/;

function safeHref(url: string): string | null {
  if (ROUTE.test(url)) return url;
  if (/^https?:\/\//i.test(url)) return url;
  return null;
}

function InlineLink({ label, url, raw }: { label: string; url: string; raw: string }) {
  const href = safeHref(url);
  if (href === null) return <>{raw}</>;

  /* `#/runs/abc` is the old shell's route syntax and stays allowed, but it is handed to <Link>
     as a path rather than left as a bare hash, or the allowed case would be a link that goes
     nowhere. An internal route navigates in place, so it never gets target=_blank. */
  if (href.startsWith("#/")) {
    return <Link to={href.slice(1)} className={LINK_CLASS}>{label}</Link>;
  }
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className={LINK_CLASS}>{label}</a>
  );
}

/** How deep bold and italic read the spans inside them: `**`ls`**` is bold code, never a bold pair of backticks. */
const NESTED = 2;

/** Inline spans: code, links, bold, italic, in that precedence order, leftmost match wins.
 *  Code is checked first so `` `[x](javascript:y)` `` stays literal instead of becoming a
 *  link. Bold and italic read their own words again, at most `NESTED` levels down: the words
 *  are always shorter than the span, so it ends, and a run of asterisks cannot build a deep
 *  stack. A code span and a link's label are never read again.
 *
 *  `matchAll` rather than an `exec` loop: it iterates a clone, so the shared `INLINE` regex
 *  never carries a `lastIndex` from one call into the next, and it advances past a zero-width
 *  match. */
function inline(value: string, keyBase: string, cite?: Cite, bare?: boolean, nest = 0): ReactNode[] {
  const inner = (words: string, key: string): ReactNode => (nest < NESTED ? inline(words, key, cite, bare, nest + 1) : words);
  const out: (ReactNode | symbol)[] = [];
  const s = value ?? "";
  let idx = 0;
  let n = 0;

  for (const m of s.matchAll(cite ? INLINE_CITES : INLINE)) {
    if (m.index > idx) out.push(s.slice(idx, m.index));
    const key = `${keyBase}i${n++}`;
    if (m[0].startsWith("[/Source")) {
      if (out.length && typeof out[out.length - 1] === "string") out[out.length - 1] = (out[out.length - 1] as string).replace(/ +$/, "");
      out.push(DROPPED);
    } else if (m[2] !== undefined) out.push(<code key={key} className={CODE_CLASS}>{m[2]}</code>);
    else if (m[4] !== undefined) {
      out.push(bare ? (m[3] ?? "") : <InlineLink key={key} label={m[3] ?? ""} url={m[4]} raw={m[0]} />);
    } else if (m[8] !== undefined) {
      const chip = cite?.(Number(m[8]), key);
      if (chip && chip !== NO_SOURCE) { apart(out, idx === m.index); out.push(chip); }
      /* No chip: while the sources are being read, or the number names none, the label is not drawn. A space left on one side of it
         goes with it, so a sentence does not end "as noted  ." */
      else {
        if (out.length && typeof out[out.length - 1] === "string") out[out.length - 1] = (out[out.length - 1] as string).replace(/ +$/, "");
        out.push(DROPPED);
      }
    } else if (m[9] !== undefined) {
      /* A mark glued to a word (`items[1]`) is an index, not a citation: it stays the text written. */
      const glued = m.index > 0 && /\w/.test(s[m.index - 1] ?? "");
      const chip = glued ? null : cite?.(Number(m[9]), key);
      if (chip === NO_SOURCE) {
        if (out.length && typeof out[out.length - 1] === "string") out[out.length - 1] = (out[out.length - 1] as string).replace(/ +$/, "");
        out.push(DROPPED);
      } else { if (chip) apart(out, idx === m.index); out.push(chip ?? m[0]); }
    } else if (m[5] !== undefined) out.push(<strong key={key} className="text-fg font-semibold">{inner(m[5], key)}</strong>);
    else if (m[6] !== undefined) out.push(<em key={key} className="italic">{inner(m[6], key)}</em>);
    else if (m[7] !== undefined) out.push(<em key={key} className="italic">{inner(m[7], key)}</em>);
    idx = m.index + m[0].length;
  }
  if (idx < s.length) out.push(s.slice(idx));
  return withoutDropped(out);
}

/** Two chips with nothing between them (`[2][3]`) are set a thin space apart: side by side they read as one number, "23", and as text so do they. */
function apart(out: (ReactNode | symbol)[], touching: boolean): void {
  if (touching && typeof out[out.length - 1] === "object") out.push("\u2009");
}

/** A label that was not drawn (`[Source 3]` with no source 3, or its closing `[/Source 3]`) leaves a place-holder, and where it stood alone in
 *  brackets ("([Source 3])") the brackets go with it, so no "()" is left in a sentence. Only brackets a label emptied: "main()" is written text. */
const DROPPED = Symbol("a label that was not drawn");

function withoutDropped(parts: (ReactNode | symbol)[]): ReactNode[] {
  parts.forEach((part, i) => {
    if (part !== DROPPED) return;
    const before = parts[i - 1];
    const after = parts[i + 1];
    if (typeof before === "string" && /\(\s*$/.test(before) && typeof after === "string" && /^\s*\)/.test(after)) {
      parts[i - 1] = before.replace(/\s*\(\s*$/, "");
      parts[i + 1] = after.replace(/^\s*\)/, "");
    }
  });
  return parts.filter((part): part is ReactNode => part !== DROPPED && part !== "");
}

/** Split a `| a | b |` row into trimmed cells, tolerant of missing outer pipes. */
function splitRow(line: string): string[] {
  let s = line.trim();
  if (s.startsWith("|")) s = s.slice(1);
  if (s.endsWith("|")) s = s.slice(0, -1);
  return s.split("|").map((c) => c.trim());
}

/** A GFM separator row: every cell is dashes, optionally colon-flanked. */
function isSeparatorRow(line: string): boolean {
  const cells = splitRow(line);
  return cells.length > 0 && cells.every((c) => /^:?-+:?$/.test(c));
}

/** A table starts at line `i`: a row with a pipe, and a separator row under it. The one test for every reader, so a paragraph's words and a list
 *  item's stop exactly where `blockLines` draws the table, and a table written straight under a line of text (no blank line, as GFM allows) is never
 *  drawn as raw pipes inside that text. */
const tableAt = (lines: string[], i: number): boolean =>
  (lines[i] ?? "").includes("|") && i + 1 < lines.length && isSeparatorRow(lines[i + 1] ?? "");

/** The colons of the separator row, as per-column alignment. `null` means the author
 *  said nothing, which hands the decision to the numeric heuristic below. */
function alignmentsOf(separator: string): ("left" | "right" | "center" | null)[] {
  return splitRow(separator).map((c) => {
    const left = c.startsWith(":");
    const right = c.endsWith(":");
    return left && right ? "center" : right ? "right" : left ? "left" : null;
  });
}

/** Does this cell read as a figure — money, a count, a percentage, a duration, a
 *  multiplier? Judged on the text with emphasis markers stripped, because a model
 *  bolding its total writes `**$56.94**` and means the number. Empty cells and
 *  placeholder dashes abstain rather than voting against. */
const NUMERIC_CELL =
  /^[+\-−]?[$€£₹]?\s?\d[\d,.]*\s*(%|x|ms|s|d|k|m|b|usd|eur|inr)?$/i;

function numericVote(cell: string): boolean | null {
  const bare = cell.replace(/[*_`]/g, "").trim();
  if (bare === "" || bare === "—" || bare === "-" || bare === "–") return null;
  return NUMERIC_CELL.test(bare);
}

/** The row that sums the ones above it, by its own first words. Only the LAST body row
 *  can be a total — a mid-table "Total assets" section header staying plain is the
 *  cheaper mistake than a mid-table row jumping out in bold. */
const TOTAL_ROW = /^(grand\s+)?(sub)?(total|sum|overall|net)\b/i;

function TableBlock({ head, rows, aligns, keyBase, cite, bare }: {
  head: string[]; rows: string[][];
  aligns?: ("left" | "right" | "center" | null)[]; keyBase: string; cite?: Cite; bare?: boolean;
}) {
  /* A column is numeric when the cells that express an opinion mostly look like figures.
     Explicit GFM alignment (the separator row's colons) always wins over the guess. */
  const numeric = head.map((_, c) => {
    const votes = rows.map((cells) => numericVote(cells[c] ?? "")).filter((v) => v !== null);
    return votes.length > 0 && votes.filter(Boolean).length * 2 >= votes.length;
  });
  const alignOf = (c: number): string => {
    const said = aligns?.[c] ?? null;
    if (said === "right") return "text-right";
    if (said === "center") return "text-center";
    if (said === "left") return "text-left";
    return numeric[c] ? "text-right" : "text-left";
  };
  const totalAt = rows.length > 1
    && TOTAL_ROW.test((rows[rows.length - 1]?.[0] ?? "").replace(/[*_`]/g, "").trim())
    ? rows.length - 1 : -1;

  return (
    <div className="scroll-x my-3">
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr>
            {head.map((cell, c) => (
              <th key={c}
                className={`${alignOf(c)} font-mono text-[0.66rem] uppercase tracking-[0.1em]
                           text-fg-dimmer font-semibold whitespace-nowrap
                           border-b border-line pb-2 pr-4`}>
                {inline(cell, `${keyBase}h${c}`, cite, bare)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {/* A row whose column count does not match the header is still rendered; a malformed
              table must produce something, not throw. */}
          {rows.map((cells, r) => (
            <tr key={r}
              className={r === totalAt
                ? "border-b border-line border-t-2 font-semibold"
                : "border-b border-line even:bg-surface-2"}>
              {cells.map((cell, c) => (
                <td key={c}
                  className={`py-2 pr-4 align-top ${alignOf(c)}${numeric[c] ? " tnum" : ""}`}>
                  {inline(cell, `${keyBase}r${r}c${c}`, cite, bare)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** How far a run of spaces and tabs reaches, in columns: a tab moves to the next stop of four, as CommonMark counts it. */
function columns(text: string): number {
  let n = 0;
  for (const ch of text) n = ch === "\t" ? n + 4 - (n % 4) : n + 1;
  return n;
}

const indentOf = (line: string): number => columns(/^[ \t]*/.exec(line)?.[0] ?? "");

/** The line with up to `n` columns of its indentation taken off. */
function dedent(line: string, n: number): string {
  let col = 0;
  let at = 0;
  while (at < line.length && col < n && (line[at] === " " || line[at] === "\t")) {
    col = line[at] === "\t" ? col + 4 - (col % 4) : col + 1;
    at += 1;
  }
  return line.slice(at);
}

/** A line that starts a block of its own, so it is not more words of the list item above it. */
const startsBlock = (line: string): boolean =>
  LIST_ITEM.test(line) || FENCE.test(line) || HEADING.test(line) || line.startsWith(">") || line.trim() === "---";

/** A list from its first item: each item's lines (its first words, then every line under it with the item's indentation taken off), and the line the
 *  list ends before. A line indented two or more columns past the list's marker belongs to the item above it (a nested list, more of its words, a
 *  fence); an item at the marker's column, or one past it, of the same kind is the next item; anything else ends the list. Two columns and not the
 *  item's text column, because a model nests `  - b` under `1. a` and means it as nested. */
function listAt(lines: string[], start: number): { ordered: boolean; first: number; items: string[][]; next: number } {
  const head = LIST_ITEM.exec(lines[start] ?? "");
  const base = columns(head?.[1] ?? "");
  const ordered = (head?.[2] ?? "").endsWith(".");
  const sibling = (line: string): RegExpExecArray | null => {
    const m = LIST_ITEM.exec(line);
    const at = m ? columns(m[1] ?? "") : -1;
    return m && at >= base && at < base + 2 && (m[2] ?? "").endsWith(".") === ordered ? m : null;
  };
  /* The first non-blank line at or after `from`. */
  const after = (from: number): number => { let at = from; while (at < lines.length && (lines[at] ?? "").trim() === "") at += 1; return at; };
  const items: string[][] = [];
  let i = start;
  for (let m = sibling(lines[i] ?? ""); m; m = i < lines.length ? sibling(lines[i] ?? "") : null) {
    const line = lines[i] ?? "";
    const text = columns(line.slice(0, line.length - (m[3] ?? "").length));
    const body = [m[3] ?? ""];
    i += 1;
    while (i < lines.length) {
      const next = after(i);
      /* Blank lines inside an item (a loose item, a nested list after a gap) are the item's when what follows them is indented under it. */
      if (next >= lines.length || indentOf(lines[next] ?? "") < base + 2) break;
      for (; i <= next; i += 1) body.push(i < next ? "" : dedent(lines[i] ?? "", text));
    }
    items.push(body);
    /* A loose list: blank lines between items are the same list, so "1." "2." "3." set apart never reads "1. 1. 1.". The blank lines are left
       unread when no item follows them. */
    const next = after(i);
    if (next > i && next < lines.length && sibling(lines[next] ?? "")) i = next;
  }
  return { ordered, first: ordered ? parseInt(head?.[2] ?? "1", 10) : 1, items, next: i };
}

/** One item: its first paragraph is the item's own words, and what stands under it (a nested list, a fence, a table, another paragraph) is blocks of
 *  their own, one level deeper, drawn through the same `blockLines` and so the same rules. Past `MAX_LIST_DEPTH` all of it is words. */
function listItem(body: string[], key: string, depth: number, fences?: FenceRenderers, cite?: Cite, bare?: boolean,
                  breaks?: boolean): ReactNode {
  let n = 1;
  if (depth + 1 >= MAX_LIST_DEPTH) n = body.length;
  else while (n < body.length && (body[n] ?? "").trim() !== "" && !startsBlock(body[n] ?? "") && !tableAt(body, n)) n += 1;
  const words = body.slice(0, n).map((line) => line.trim()).filter(Boolean).join(breaks ? "\n" : " ");
  const rest = body.slice(n);
  return (
    <>
      {inline(words, key, cite, bare)}
      {rest.some((line) => line.trim()) ? blockLines(rest, fences, cite, bare, depth + 1, breaks) : null}
    </>
  );
}

/**
 * Never throws: a construct this subset does not recognise falls through to the paragraph
 * branch instead of raising.
 */
function blocks(markdown: string, fences?: FenceRenderers, cite?: Cite, bare?: boolean, breaks?: boolean): ReactNode[] {
  return blockLines(String(markdown ?? "").split(/\r\n|\r|\n/), fences, cite, bare, 0, breaks);
}

/** `depth` is how many list items these lines stand inside. `breaks`: a single newline inside a paragraph, a quote or a list item's words
 *  is a line break, as a chat answer is read (a poem keeps its lines); without it the lines join into one paragraph, as CommonMark has it. */
function blockLines(lines: string[], fences: FenceRenderers | undefined, cite: Cite | undefined, bare: boolean | undefined,
                    depth: number, breaks?: boolean): ReactNode[] {
  const joined = breaks ? "\n" : " ";
  const kept = breaks ? " whitespace-pre-line" : "";
  const out: ReactNode[] = [];
  let i = 0;
  let k = 0;

  while (i < lines.length) {
    const line = lines[i] ?? "";
    const key = `b${k++}`;

    if (line.trim() === "") { i += 1; continue; }

    const fence = FENCE.exec(line);
    if (fence) {
      /* The closing fence has to be at least as long as the opening one, which is how a
         fenced block can itself contain a shorter run of backticks. */
      const close = new RegExp("^`{" + (fence[1] ?? "```").length + ",}\\s*$");
      i += 1;
      const body: string[] = [];
      while (i < lines.length && !close.test(lines[i] ?? "")) { body.push(lines[i] ?? ""); i += 1; }
      i += 1;                                /* skip the closing fence, or EOF if unclosed */

      /* The info string is untrusted text used as an object key, so the lookup must be an
         own-property check: ` ```constructor ` would otherwise walk the prototype chain, find
         Object's constructor, and hand this renderer a function that was never a fence
         component. Anything not explicitly registered, including every ordinary language tag,
         falls through to the literal block below. */
      const info = (fence[2] ?? "").trim().toLowerCase();
      const Custom = fences && Object.prototype.hasOwnProperty.call(fences, info)
        ? fences[info] : undefined;
      if (Custom) {
        out.push(<Custom key={key} body={body.join("\n")} />);
        continue;
      }
      out.push(
        /* Literal. The body is a text child and is never routed through inline() — a
           `javascript:` link inside a code fence is a code sample, not a link. */
        <pre key={key} className="scroll-x bg-surface-2 rounded-sm p-3 my-2">
          <code className="font-mono text-xs text-fg">{body.join("\n")}</code>
        </pre>,
      );
      continue;
    }

    if (line.trim() === "---") {
      out.push(<hr key={key} className="border-0 border-t border-line my-4" />);
      i += 1;
      continue;
    }

    const heading = HEADING.exec(line);
    if (heading) {
      const level = (heading[1] ?? "#").length;
      const Tag = HEADING_TAGS[level - 1] ?? "h6";
      out.push(
        <Tag key={key} className={HEADING_CLASS[level - 1] ?? ""}>
          {inline((heading[2] ?? "").trim(), key, cite, bare)}
        </Tag>,
      );
      i += 1;
      continue;
    }

    if (tableAt(lines, i)) {
      const head = splitRow(line);
      const aligns = alignmentsOf(lines[i + 1] ?? "");
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && (lines[i] ?? "").trim() !== "" && (lines[i] ?? "").includes("|")) {
        rows.push(splitRow(lines[i] ?? ""));
        i += 1;
      }
      out.push(<TableBlock key={key} head={head} rows={rows} aligns={aligns} keyBase={key} cite={cite} bare={bare} />);
      continue;
    }

    if (line.startsWith(">")) {
      const body: string[] = [];
      while (i < lines.length && (lines[i] ?? "").startsWith(">")) {
        body.push((lines[i] ?? "").replace(/^>\s?/, ""));
        i += 1;
      }
      out.push(
        <blockquote key={key} className="border-l-2 border-line pl-3 my-2 text-fg-dim">
          <p className={kept.trim() || undefined}>{inline(body.join(joined).trim(), key, cite, bare)}</p>
        </blockquote>,
      );
      continue;
    }

    if (LIST_ITEM.test(line)) {
      const list = listAt(lines, i);
      i = list.next;
      const items = list.items.map((body, n) => (
        <li key={n} className={kept.trim() || undefined}>{listItem(body, `${key}l${n}`, depth, fences, cite, bare, breaks)}</li>));
      const cls = `pl-5 ${depth ? "my-1" : "my-2"} text-fg ${list.ordered ? "list-decimal" : BULLETS[Math.min(depth, BULLETS.length - 1)]}`;
      /* The number the list was written from: text that cuts a list leaves the next one to carry on from the number written, not from 1. A number too big to count from is 1. */
      out.push(list.ordered ? <ol key={key} className={cls} start={list.first > 1 && list.first < 1e9 ? list.first : undefined}>{items}</ol>
                            : <ul key={key} className={cls}>{items}</ul>);
      continue;
    }

    /* Paragraph: blank-line separated. A list item ends the paragraph and starts its own
       list, so a label line like `**Pros:**` followed by `* item` lines renders the label
       and then the list; a table does the same (`tableAt`, the test the branch above
       draws it by, so the paragraph never ends on a line nothing else would take). A
       heading directly under a paragraph line with no blank line between them is still
       swallowed into the paragraph. */
    const para: string[] = [];
    while (i < lines.length && (lines[i] ?? "").trim() !== "" && !LIST_ITEM.test(lines[i] ?? "") && !tableAt(lines, i)) {
      para.push(lines[i] ?? "");
      i += 1;
    }
    out.push(<p key={key} className={`my-2 text-fg${kept}`}>{inline(para.join(joined), key, cite, bare)}</p>);
  }

  return out;
}

/** Render untrusted markdown. `source` is typed as a string and arrives from the API, so it
 *  is coerced anyway: a briefing body that came back null must render as nothing, not throw
 *  inside whichever card was showing it. `bare` draws a link as its label and nothing else, for
 *  text a stranger wrote that is shown in the console's own chrome (a space's tile). */
export function Markdown({ source, fences, cite, bare, breaks }: {
  source: string; fences?: FenceRenderers; cite?: Cite; bare?: boolean;
  /** A single newline is a line break (`blockLines`): a chat answer's lines as the model wrote them. */
  breaks?: boolean;
}) {
  return <>{blocks(source, fences, cite, bare, breaks)}</>;
}

/** The `[n]` marks `Markdown` would hand a `cite`, in the order they first appear: found by the
 *  renderer's own pass, so a mark inside a code fence, a code span or a link is not one. */
export function citedMarks(source: string): number[] {
  const seen: number[] = [];
  blocks(source, undefined, (n) => { if (!seen.includes(n)) seen.push(n); return null; });
  return seen;
}

/** A line of Markdown as the plain words it says, for a one-line preview (a log row): the marks of code, links, bold, italic and a
 *  heading, quote or list go, the words they hold stay, and a source mark (`[Source n]`, `[n]` not glued to a word) goes. Read with
 *  the renderer's own spans, so a preview never shows a mark the answer would not. */
export function plainText(source: string, nest = 0): string {
  const s = String(source ?? "").replace(/^\s*(?:#{1,6}\s+|>\s?|(?:[-*+]|\d{1,3}\.)\s+)/, "");
  let out = "";
  let idx = 0;
  for (const m of s.matchAll(INLINE_CITES)) {
    out += s.slice(idx, m.index);
    const words = m[2] ?? m[3] ?? m[5] ?? m[6] ?? m[7];
    const glued = m[9] !== undefined && m.index > 0 && /\w/.test(s[m.index - 1] ?? "");
    out += words !== undefined ? (m[2] !== undefined || nest >= NESTED ? words : plainText(words, nest + 1)) : glued ? m[0] : "";
    idx = m.index + m[0].length;
  }
  return (out + s.slice(idx)).replace(/\s+/g, " ").trim();
}
