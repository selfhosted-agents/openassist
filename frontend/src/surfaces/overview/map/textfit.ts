/* A server's words as an SVG text can hold them: every character that acts written out (the same `visible` that `Shown` draws, which cannot go inside `<text>`), and cut either to a count
 * of characters (`fit`) or to the width there is (`fitPx`), by measuring them in the font they are drawn in: an "i" and a "w" are not the same width, and a column that has grown has room
 * for more. Without a canvas (a test) the measure estimates by the font's average character. */
import { visible } from "../../../kernel/lib/visible";

/** `text` made visible and cut to `n` characters. */
export const fit = (text: string, n: number): string => {
  const shown = visible(text);
  return shown.length > n ? `${shown.slice(0, n - 1)}…` : shown;
};

let context: CanvasRenderingContext2D | null | undefined;
const widths = new Map<string, number>();

function canvas(): CanvasRenderingContext2D | null {
  if (context !== undefined) return context;
  context = null;
  /* Vitest's mode is `test`: jsdom has no canvas and says so on the console, so a test measures by estimate. */
  if (typeof document === "undefined" || import.meta.env.MODE === "test") return context;
  try { context = document.createElement("canvas").getContext("2d"); } catch { context = null; }
  return context;
}

const family = (): string => (typeof document === "undefined" ? "sans-serif" : getComputedStyle(document.body).fontFamily || "sans-serif");

/** How wide `text` is when drawn at `size` px, in `weight`, in the page's sans face or its mono one. */
export function measure(text: string, size: number, weight: number, mono: boolean): number {
  const c = canvas();
  if (!c) return text.length * size * (mono ? 0.6 : 0.54);
  const font = `${weight} ${size}px ${mono ? "ui-monospace, Menlo, monospace" : family()}`;
  const key = `${font}|${text}`;
  const known = widths.get(key);
  if (known !== undefined) return known;
  c.font = font;
  const w = c.measureText(text).width;
  if (widths.size > 2000) widths.clear();
  widths.set(key, w);
  return w;
}

/** `text` cut with an ellipsis so that it is no wider than `max` px. */
export function fitPx(text: string, max: number, size: number, weight = 400, mono = false): string {
  const shown = visible(text);
  if (measure(shown, size, weight, mono) <= max) return shown;
  let lo = 0, hi = shown.length;
  while (lo < hi) {
    const mid = Math.ceil((lo + hi) / 2);
    if (measure(`${shown.slice(0, mid).trimEnd()}…`, size, weight, mono) <= max) lo = mid; else hi = mid - 1;
  }
  return lo > 0 ? `${shown.slice(0, lo).trimEnd()}…` : "…";
}
