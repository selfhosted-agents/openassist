/* What the stylesheet must say for a class or a utility on an element to work at all, read off `src/index.css`: jsdom has no cascade layers, so no component test can see it. */
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

const CSS = readFileSync(join(process.cwd(), "src/index.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

/** The body of every `@layer <name> { … }` block, braces counted. */
function layer(name: string): string {
  let out = "";
  for (let at = CSS.indexOf(`@layer ${name} {`); at >= 0; at = CSS.indexOf(`@layer ${name} {`, at + 1)) {
    let end = CSS.indexOf("{", at) + 1;
    for (let depth = 1; depth > 0; end++) depth += CSS[end] === "{" ? 1 : CSS[end] === "}" ? -1 : 0;
    out += CSS.slice(CSS.indexOf("{", at) + 1, end - 1);
  }
  return out;
}

describe("a bare form control", () => {
  const files = readdirSync(join(process.cwd(), "src"), { recursive: true, encoding: "utf8" }).filter((f) => f.endsWith(".tsx"));
  const wearing = files.filter((f) => /(?:className=|= )["`]input /.test(readFileSync(join(process.cwd(), "src", f), "utf8")));

  it("wears a class the stylesheet has, in a layer its own utilities (`h-8`, `w-auto`, `min-h-11`) win over", () => {
    expect(wearing.length).toBeGreaterThan(0);
    expect(layer("components")).toMatch(/\.input \{[^}]*border: 1px solid var\(--line-ctl\)[^}]*padding:/);
  });
});
