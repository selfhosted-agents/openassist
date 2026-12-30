/* The strip's time axis: where a moment sits across it, and where each label goes. Linear over the recent stretch (at least five minutes, at most the hour the page holds); when the
 * day has runs before that, a compressed stretch at the left stands for them ("earlier · n runs"). A replayed run has one linear stretch from its first call to its last. */
import { MIN_AXIS_MS } from "../scale";

export type Seg = { a: number; b: number; x0: number; x1: number; lin: boolean };
export type Axis = { segs: Seg[]; start: number; end: number; compressed: boolean };

const EARLY_SHARE = 0.18;
const LEAD_MS = 10_000;
/** The compressed stretch is drawn only when the day started this much before the linear one. */
const EARLY_GAP_MS = 10 * 60_000;

export function liveAxis(now: number, windowMs: number, first: number | null, dayStart: number, earlier: boolean): Axis {
  const start = Math.max(now - windowMs, Math.min((first ?? now) - LEAD_MS, now - MIN_AXIS_MS));
  const end = Math.max(now + 3000, start + MIN_AXIS_MS);
  if (earlier && start - dayStart > EARLY_GAP_MS) {
    return { segs: [{ a: dayStart, b: start, x0: 0, x1: EARLY_SHARE, lin: false }, { a: start, b: end, x0: EARLY_SHARE, x1: 1, lin: true }], start, end, compressed: true };
  }
  return { segs: [{ a: start, b: end, x0: 0, x1: 1, lin: true }], start, end, compressed: false };
}

export function recordedAxis(first: number, last: number): Axis {
  const start = first - LEAD_MS, end = Math.max(last + LEAD_MS, start + MIN_AXIS_MS / 5);
  return { segs: [{ a: start, b: end, x0: 0, x1: 1, lin: true }], start, end, compressed: false };
}

/** Where a moment sits, 0 to 1 across the strip. */
export function xOf(axis: Axis, t: number): number {
  const seg = axis.segs.find((s) => t <= s.b) ?? axis.segs[axis.segs.length - 1]!;
  const at = Math.max(seg.a, Math.min(seg.b, t));
  return seg.x0 + ((at - seg.a) / (seg.b - seg.a)) * (seg.x1 - seg.x0);
}

/** The moment at a place across the strip. */
export function tOf(axis: Axis, f: number): number {
  const seg = axis.segs.find((s) => f <= s.x1) ?? axis.segs[axis.segs.length - 1]!;
  return seg.a + ((Math.max(seg.x0, Math.min(seg.x1, f)) - seg.x0) / (seg.x1 - seg.x0)) * (seg.b - seg.a);
}

const LIN = [5, 10, 15, 30, 60, 120, 300, 600].map((s) => s * 1000);
const COMPRESSED = [900, 1800, 3600, 7200, 14400, 21600, 43200].map((s) => s * 1000);

export type Tick = { t: number; f: number; seconds: boolean };

/** How far a label's centre stands from the break, in px: half its width (9.5 px mono, about 5.7 px a character, and its padding) and a few px of air. A time with
 *  seconds ("01:56:20 PM") is about 67 px wide, so the 32 px that keeps "12:00 PM" clear left it touching the break at some times of day. */
export const BREAK_CLEAR_PX = { clock: 32, seconds: 40 } as const;

/** Labels about 74 px apart, on round clock times, kept off the edges, off the "now" line and off the break between the stretches. */
export function ticks(axis: Axis, widthPx: number, nowT: number | null): Tick[] {
  const out: Tick[] = [];
  axis.segs.forEach((seg) => {
    const span = seg.b - seg.a, px = (seg.x1 - seg.x0) * widthPx;
    const step = (seg.lin ? LIN : COMPRESSED).find((s) => (px / span) * s >= 74);
    if (!step) return;
    const base = new Date(seg.a).setHours(0, 0, 0, 0);
    for (let c = base + Math.ceil((seg.a - base) / step) * step; c <= seg.b; c += step) {
      const f = xOf(axis, c), x = f * widthPx;
      if (x < 24 || widthPx - x < 28) continue;
      if (nowT !== null && Math.abs(x - xOf(axis, nowT) * widthPx) < 58) continue;
      const seconds = seg.lin && step < 60_000;
      if (axis.segs.slice(1).some((b) => Math.abs(x - b.x0 * widthPx) < BREAK_CLEAR_PX[seconds ? "seconds" : "clock"])) continue;
      out.push({ t: c, f, seconds });
    }
  });
  return out;
}
