/* The Clarity theme is one file in two sets. The dark set is written twice (the OS query and
 * the explicit attribute), so this holds the copies identical, and holds the light set to the
 * same names: a token only one set defines is a colour that goes missing in the other theme. It
 * also holds the mark and its now line to their contrast, in both sets. */
import { describe, expect, it } from "vitest";

import { TOKENS_CSS } from "./fixtures/tokens";

function block(opener: string): string {
  const at = TOKENS_CSS.indexOf(`${opener} {`);
  expect(at, `tokens.css has no ${opener} block`).toBeGreaterThan(-1);
  return TOKENS_CSS.slice(at, TOKENS_CSS.indexOf("}", at));
}
const decls = (css: string) =>
  [...css.matchAll(/(--[a-z0-9-]+):\s*([^;]+);/g)].map(([, name, value]) => [name, value!.trim()] as const);

describe("the Clarity tokens", () => {
  const dark = decls(block(':root[data-theme="dark"]'));

  it("write the dark set identically for the OS query and for data-theme", () => {
    expect(decls(block(':root:not([data-theme="light"])'))).toEqual(dark);
  });

  it("define every themed name in the light set too", () => {
    const light = new Set(decls(block(":root")).map(([name]) => name));
    expect(dark.map(([name]) => name).filter((name) => !light.has(name))).toEqual([]);
  });

  it("carry the prototype's accent, the four hues and their grounds in both sets", () => {
    const names = dark.map(([name]) => name);
    for (const name of ["--brand", "--signal", "--signal-solid", "--here", "--sent", "--stop", "--stop-soft",
                        "--line-ctl", "--rail", "--shadow-3", "--scrim"]) expect(names).toContain(name);
  });

  it("re-step the type in compact density", () => {
    expect(block(':root[data-density="compact"]')).toMatch(/--fs-body:\s*0\.875rem/);
  });
});

/** WCAG's contrast ratio of two `#rrggbb` colours. */
function contrast(a: string, b: string): number {
  const light = (hex: string) => {
    const [r, g, bl] = [1, 3, 5].map((at) => parseInt(hex.slice(at, at + 2), 16) / 255)
      .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
    return 0.2126 * r! + 0.7152 * g! + 0.0722 * bl!;
  };
  const [hi, lo] = [light(a), light(b)].sort((x, y) => y - x);
  return (hi! + 0.05) / (lo! + 0.05);
}

describe("the mark and its now line", () => {
  const SETS = { light: ":root", dark: ':root[data-theme="dark"]' };
  /* Where the mark and its line stand: the page, a card, the rail's foot, the phone's top bar. */
  const GROUNDS = ["--bg", "--surface", "--rail"];
  const token = (set: string, name: string) => new Map(decls(block(set))).get(name)!;

  for (const [theme, set] of Object.entries(SETS)) {
    describe(`in the ${theme} set`, () => {
      it.each(["--signal", "--fg-dimmer", "--brand", "--stop"])("draws the pane's %s at 3:1 on every ground", (ink) => {
        for (const ground of GROUNDS) expect(contrast(token(set, ink), token(set, ground)), `${ink} on ${ground}`).toBeGreaterThanOrEqual(3);
      });

      it("reads the lead verb's words, in --brand-ink on --brand, at 4.5:1: the Allow button's sub-label wears that ink", () => {
        expect(contrast(token(set, "--brand-ink"), token(set, "--brand"))).toBeGreaterThanOrEqual(4.5);
      });

      it("reads the now line, in --fg-dim, at 4.5:1 on every ground", () => {
        for (const ground of GROUNDS) expect(contrast(token(set, "--fg-dim"), token(set, ground)), `--fg-dim on ${ground}`).toBeGreaterThanOrEqual(4.5);
      });
    });
  }
});
