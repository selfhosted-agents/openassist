/* THE CENSUS OVER TODAY: no component under `surfaces/today/` draws a literal of its own. Every sentence, label and accessible name the page shows is composed in `words.ts` from a read,
 * and a component takes it from there, so the page's copy is one file to read and one place to change. This walks each component's syntax tree for the places a literal reaches a
 * reader: text between tags, a string or template in braces between tags, and a string given to an attribute that is read aloud or drawn (`aria-label`, `title`, `label`, `read`,
 * `placeholder`, `alt`). Class names, test ids, routes and icon names are not words and are not looked at. */
import fs from "node:fs";
import path from "node:path";

import ts from "typescript";
import { describe, expect, it } from "vitest";

const DIR = path.resolve(__dirname, "../src/surfaces/today");
const WORDS = /[A-Za-z]{2}/;
const SPOKEN = new Set(["aria-label", "title", "label", "placeholder", "alt", "read", "busyLabel", "sendLabel"]);

const literal = (node: ts.Node | undefined): node is ts.StringLiteral | ts.NoSubstitutionTemplateLiteral | ts.TemplateExpression =>
  node !== undefined && (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node) || ts.isTemplateExpression(node));

/** Every literal a component hands to a reader, as the source it was written in. */
function drawn(source: string): string[] {
  const tree = ts.createSourceFile("component.tsx", source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const found: string[] = [];
  const walk = (node: ts.Node): void => {
    if (ts.isJsxText(node) && WORDS.test(node.text)) found.push(node.text.trim());
    if (ts.isJsxExpression(node) && (ts.isJsxElement(node.parent) || ts.isJsxFragment(node.parent)) && literal(node.expression) && WORDS.test(node.expression.getText())) found.push(node.expression.getText());
    if (ts.isJsxAttribute(node) && SPOKEN.has(node.name.getText())) {
      const value = node.initializer && ts.isJsxExpression(node.initializer) ? node.initializer.expression : node.initializer;
      if (literal(value)) found.push(`${node.name.getText()}=${value.getText()}`);
    }
    ts.forEachChild(node, walk);
  };
  walk(tree);
  return found;
}

describe("the census over Today", () => {
  const components = fs.readdirSync(DIR).filter((name) => name.endsWith(".tsx"));

  it("looks at every component of the page, the digest card among them", () => {
    expect(components).toContain("DigestCard.tsx");
    expect(components.length).toBeGreaterThan(10);
  });

  it.each(components)("%s draws no literal of its own", (file) => {
    expect(drawn(fs.readFileSync(path.join(DIR, file), "utf8"))).toEqual([]);
  });

  it("would catch one: text, a braced string and a spoken attribute", () => {
    const probe = 'export const A = () => <p title="Hello there" aria-label={`Hi ${1}`}>Words here{"and more"}</p>;';
    expect(drawn(probe)).toEqual(['title="Hello there"', "aria-label=`Hi ${1}`", "Words here", '"and more"']);
  });
});
