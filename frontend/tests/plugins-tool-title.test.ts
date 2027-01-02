/* A tool's name as a title. The name comes from the connector, so a long one with no closing `__` is read in time
 * proportional to its length, never in time that doubles with each dash. Pure: no browser. */
import { describe, expect, it } from "vitest";
import { toolTitle } from "../src/surfaces/plugins/words";

describe("toolTitle", () => {
  it("drops the connector prefix, a dashed one too, and reads the rest as words", () => {
    expect(toolTitle("read_multiple_files")).toBe("Read multiple files");
    expect(toolTitle("mcp__files__read_multiple_files")).toBe("Read multiple files");
    expect(toolTitle("mcp__google-drive-v2__list_files")).toBe("List files");
    expect(toolTitle("mcp__files__")).toBe("mcp__files__");
  });

  it("reads a long connector name with no closing separator at once", () => {
    const name = `mcp__a${"-a".repeat(26)}!`;
    const started = performance.now();
    expect(toolTitle(name)).toBe(name.replace(/[_-]+/g, " ").trim().replace(/^m/, "M"));
    expect(performance.now() - started).toBeLessThan(250);
  });
});
