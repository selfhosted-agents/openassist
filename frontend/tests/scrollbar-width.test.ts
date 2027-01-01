/* The one scrollbar width, read off `src/index.css`: an unlayered rule beats every utility, so a strip that asks for no bar (`[scrollbar-width:none]`, `ScrollNav`) drew one.
 * jsdom has no cascade layers, so no component test can see it. */
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, it } from "vitest";

const CSS = readFileSync(join(process.cwd(), "src/index.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

it("sets every element's scrollbar width in the base layer, and nowhere outside it", () => {
  const layered = "@layer base { * { scrollbar-width: thin; } }";
  expect(CSS).toContain(layered);
  expect(CSS.replace(layered, "")).not.toMatch(/(^|\s)\* \{\s*scrollbar-width/);
});
