/* Memory's legend: each row's first entry is a label key `LabelTag` can look up, so the tag
 * beside each phrase actually draws. Passing the shown words ("yours") drew nothing. */
import { describe, expect, it } from "vitest";
import { LABELS } from "../src/kernel/ui/claims/words";
import { LEGEND } from "../src/surfaces/memory/words";

describe("Memory legend", () => {
  it("names labels by key, each with words to show", () => {
    expect(LEGEND.map(([key]) => key)).toEqual(["own", "outside", "tainted-derived"]);
    for (const [key, means] of LEGEND) {
      expect(LABELS[key]?.word, key).toBeTruthy();
      expect(means.length).toBeGreaterThan(0);
    }
  });
});
