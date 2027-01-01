/* The chat "..." menu glyph: three dots drawn as the set's pips (a 0.6-radius circle the 1.7
 * stroke closes solid), not 0.01-long lines only as wide as the stroke. */
import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Icon } from "../src/kernel/ui/Icon";

describe("more icon", () => {
  it("draws three pip dots", () => {
    const { container } = render(<Icon name="more" />);
    const d = container.querySelector("path")?.getAttribute("d") ?? "";
    expect(d.match(/a\.6\.6/g)).toHaveLength(6);
    expect(d).not.toContain("h.01");
  });
});
