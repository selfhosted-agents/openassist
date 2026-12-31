/* How a kept claim reads in one line: "Saved to memory: “Prefers 2026 files”" in the thread, "Noted: “Prefers 2026 files”" on the mark. One place, so the two cannot word it apart. */

/** The longest quote of a kept claim the line draws; the whole of every claim is its hover. */
const QUOTE_CHARS = 120;

/** "“Prefers 2026 files”", or the first claim cut short, and how many more the run kept. */
export function savedWords(added: readonly string[]): string {
  const first = String(added[0] ?? "").trim();
  const quote = first.length > QUOTE_CHARS ? `${first.slice(0, QUOTE_CHARS - 1).trimEnd()}…` : first;
  return `“${quote}”${added.length > 1 ? ` and ${added.length - 1} more` : ""}`;
}
