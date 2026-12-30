/* The plate, laid out for a width. Pure: places, streets and the walk between two places come from here, so the scene and the figures cannot
 * disagree. One unit is one CSS pixel at any width, so a label is the size it says.
 *
 * THE SHAPE IS THE SECURITY MODEL. The plate is your machine. A wall crosses it and the gate is the one way through. Your side is in front;
 * the sealed rooms are behind, nearest the gate first. A walk between the two sides goes up the avenue and through the arch, because a
 * call does. It holds at any width: a phone is the same plan with fewer columns and more rows. */
import type { PlaceId } from "./where";

export type Kind = "chats" | "memory" | "tasks" | "vault" | "box" | "room" | "add" | "more";
export type Lot = { id: PlaceId | "add" | "more"; kind: Kind; name: string; x: number; base: number; street: number; side: "home" | "rooms" };
export type RoomInput = { name: string; title: string };
export type Plan = {
  width: number; height: number; scale: number; narrow: boolean;
  plate: { x: number; y: number; w: number; h: number };
  avenue: number; wallY: number; gateStand: number;
  lots: Lot[];
  streets: { y: number; from: number; to: number }[];
  trees: { x: number; y: number; size: number }[];
  /** Rooms past what the plate draws; the last lot says how many. */
  hidden: number;
};
export type Point = { x: number; y: number };

const PAD = 10;
/** Rooms drawn at most; past this the last lot is "N more", which leads to Plugins. */
export const MAX_ROOMS = 23;

function columns(width: number): number {
  if (width < 520) return 2;
  if (width < 760) return 4;
  return width < 1040 ? 4 : 6;
}

/** The x of the `i`th lot of a row: nearest the avenue first, alternating sides, so a row with few rooms sits by the gate. */
function lotX(i: number, avenue: number, step: number, inset: number): number {
  const side = i % 2 === 0 ? -1 : 1;
  return avenue + side * (inset + Math.floor(i / 2) * step);
}

export function planFor(width: number, rooms: readonly RoomInput[]): Plan {
  const narrow = width < 520;
  const scale = narrow ? 0.74 : width < 760 ? 0.86 : 1;
  const avenue = Math.round(width / 2);
  const cols = columns(width);
  const inner = width - 2 * PAD;
  const half = inner / 2;
  const step = (half - 24 * scale) / (cols / 2);
  const inset = step / 2 + 14 * scale;
  const streetH = 26 * scale;
  const rowH = Math.round((narrow ? 136 : 150) * scale + streetH);
  const top = Math.round((narrow ? 100 : 112) * scale);
  const labelH = 24;

  const hidden = Math.max(0, rooms.length - MAX_ROOMS);
  const shown = rooms.slice(0, MAX_ROOMS);
  const backs: { id: Lot["id"]; kind: Kind; name: string }[] = [
    { id: "box", kind: "box", name: "Box" },
    ...shown.map((room) => ({ id: `room:${room.name}` as PlaceId, kind: "room" as const, name: room.title })),
    hidden ? { id: "more" as const, kind: "more" as const, name: `${hidden} more` } : { id: "add" as const, kind: "add" as const, name: "Add a connector" },
  ];
  const backRows = Math.ceil(backs.length / cols);

  const lots: Lot[] = [];
  const streets: Plan["streets"] = [];
  const firstBase = top + (backRows - 1) * rowH;
  backs.forEach((lot, i) => {
    const row = Math.floor(i / cols);
    const base = firstBase - row * rowH;
    lots.push({ ...lot, x: lotX(i % cols, avenue, step, inset), base, street: base + streetH / 2 + 2, side: "rooms" });
  });
  for (let row = 0; row < backRows; row++) {
    const inRow = lots.filter((lot) => lot.base === firstBase - row * rowH);
    const xs = inRow.map((lot) => lot.x);
    streets.push({ y: firstBase - row * rowH + streetH / 2 + 2, from: Math.min(...xs, avenue) - 46 * scale, to: Math.max(...xs, avenue) + 46 * scale });
  }

  const wallY = firstBase + streetH + labelH + Math.round(134 * scale);
  const gateStand = wallY + 20 * scale;
  const homeTop = wallY + Math.round((narrow ? 176 : 158) * scale);
  const homeStep = narrow ? rowH + Math.round(66 * scale) : 0;
  const wide = narrow ? step : Math.min(step * (cols >= 6 ? 1.35 : 1), 210);
  const home: { id: PlaceId; kind: Kind; name: string; col: number; row: number }[] = narrow
    ? [{ id: "chats", kind: "chats", name: "Chats", col: 0, row: 0 }, { id: "tasks", kind: "tasks", name: "Tasks", col: 1, row: 0 },
       { id: "memory", kind: "memory", name: "Memory", col: 0, row: 1 }, { id: "vault", kind: "vault", name: "Vault", col: 1, row: 1 }]
    : [{ id: "chats", kind: "chats", name: "Chats", col: 0, row: 0 }, { id: "tasks", kind: "tasks", name: "Tasks", col: 1, row: 0 },
       { id: "memory", kind: "memory", name: "Memory", col: 2, row: 0 }, { id: "vault", kind: "vault", name: "Vault", col: 3, row: 0 }];
  for (const lot of home) {
    const base = homeTop + lot.row * homeStep;
    lots.push({ id: lot.id, kind: lot.kind, name: lot.name, x: lotX(lot.col, avenue, wide, wide / 2 + 16 * scale), base, street: base + streetH / 2 + 2, side: "home" });
  }
  const homeBases = [...new Set(home.map((lot) => homeTop + lot.row * homeStep))];
  for (const base of homeBases) {
    const xs = lots.filter((lot) => lot.base === base).map((lot) => lot.x);
    streets.push({ y: base + streetH / 2 + 2, from: Math.min(...xs) - 66 * scale, to: Math.max(...xs) + 66 * scale });
  }
  const bottom = Math.max(...homeBases) + streetH + labelH + (narrow ? 44 : 26);

  /* A few arches of hedge, fixed, behind the wall. They are the scene's only ornament, and they never move. */
  const trees: Plan["trees"] = [];
  const line = wallY - 16 * scale;
  const hedge: [number, number][] = narrow ? [[0.14, 0.8], [0.25, 0.62], [0.76, 0.66], [0.87, 0.82]]
    : [[0.08, 1], [0.115, 0.74], [0.3, 0.7], [0.33, 0.92], [0.67, 0.86], [0.705, 0.68], [0.885, 0.76], [0.92, 1]];
  for (const [dx, size] of hedge) trees.push({ x: PAD + inner * dx, y: line, size: size * scale });

  return { width, height: bottom + 12, scale, narrow, plate: { x: PAD, y: 8, w: inner, h: bottom - 8 }, avenue, wallY, gateStand, lots, streets, trees, hidden };
}

/** Where a figure stands at a place: the street at its door, or on the avenue before the arch. */
export function doorOf(plan: Plan, place: PlaceId): Point {
  if (place === "gate") return { x: plan.avenue, y: plan.gateStand };
  const lot = plan.lots.find((one) => one.id === place) ?? plan.lots.find((one) => one.id === "chats");
  return lot ? { x: lot.x, y: lot.street } : { x: plan.avenue, y: plan.gateStand };
}

/** The walk between two points: along a street, up the avenue, along a street. It keeps to the streets, and a walk that crosses the wall
 *  goes through the arch because the avenue does. */
export function walk(plan: Plan, from: Point, to: Point): Point[] {
  if (Math.abs(from.y - to.y) < 1) return [from, to];
  const points = [from];
  if (from.x !== plan.avenue) points.push({ x: plan.avenue, y: from.y });
  if (to.x !== plan.avenue) points.push({ x: plan.avenue, y: to.y });
  points.push(to);
  return points;
}

export const lengthOf = (points: readonly Point[]): number =>
  points.slice(1).reduce((sum, point, i) => {
    const from = points[i] as Point;
    return sum + Math.hypot(point.x - from.x, point.y - from.y);
  }, 0);

/** The point `distance` along a walk. */
export function along(points: readonly Point[], distance: number): Point {
  let left = distance;
  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1] as Point; const b = points[i] as Point;
    const leg = Math.hypot(b.x - a.x, b.y - a.y);
    if (left <= leg && leg > 0) return { x: a.x + ((b.x - a.x) * left) / leg, y: a.y + ((b.y - a.y) * left) / leg };
    left -= leg;
  }
  return points[points.length - 1] as Point;
}
