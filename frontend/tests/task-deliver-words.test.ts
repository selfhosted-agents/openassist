/* Where a task says its result shows up: Today reads the newest run day or night, so the words
 * must not claim only overnight runs arrive there. */
import { describe, expect, it } from "vitest";
import { deliverWords, type Job } from "../src/surfaces/tasks/words";

describe("deliverWords", () => {
  it("says Today, with no overnight qualifier", () => {
    expect(deliverWords({ deliver: ["today"] } as Job)).toBe("Today");
  });
  it("keeps Activity only for a task that lists nowhere", () => {
    expect(deliverWords({ deliver: [] } as unknown as Job)).toBe("Activity only");
    expect(deliverWords({} as Job)).toBe("Activity only");
  });
});
