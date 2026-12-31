/* The rules a test reads off the stylesheet itself: the mark's block of `src/index.css`, cut out whole, so jsdom can compute what the mark looks like in each state without
 * parsing the rest of the file (Tailwind's own directives). */
import { readFileSync } from "node:fs";
import { join } from "node:path";

const WHOLE = readFileSync(join(process.cwd(), "src/index.css"), "utf8");
const FROM = WHOLE.indexOf("the mark, live");
const TO = WHOLE.indexOf("/* A line that says what is being read or waited for");

export const INDEX_CSS = WHOLE.slice(FROM, TO).replace(/^[^\n]*\n/, "");
