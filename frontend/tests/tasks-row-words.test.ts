/* What a Tasks row says, from the job's own facts: its schedule in the room a row has, its dot and its one line, and the header's count. */
import { describe, expect, it } from "vitest";
import { counts, rowState, whenSaid, whenShort, type Job } from "../src/surfaces/tasks/words";

const job = (over: Partial<Job> = {}): Job => ({
  name: "curate", title: "Tidy memory", summary: "Tidies what it remembers", group: "memory", icon: "memory", trigger: "schedule", enabled: true, every: "day", on: "mon", at: "03:00", ...over,
} as Job);

describe("a schedule in the room of a row", () => {
  it("is the time for a daily job and the day with it for any other", () => {
    expect(whenShort(job())).toBe("03:00 AM");
    expect(whenShort(job({ every: "week", on: "sun", at: "07:00" }))).toBe("Sun 07:00 AM");
    expect(whenShort(job({ every: "weekday", at: "08:30" }))).toBe("Weekdays 08:30 AM");
    expect(whenShort(job({ every: "once", on: "2026-12-01", at: "09:00" }))).toMatch(/^Dec 1 09:00 AM$/);
    expect(whenShort(job({ every: "interval", on: "30", at: undefined, when: "every 30 minutes" }))).toBe("Every 30 minutes");
  });

  it("names the zone as it is on the day a run falls on, not today's: a July run in Los Angeles is PDT whatever today is", () => {
    const la = { tz: "America/Los_Angeles", at: "09:00" };
    expect(whenShort(job({ ...la, every: "once", on: "2026-07-15" }))).toBe("Jul 15 09:00 AM PDT");
    expect(whenShort(job({ ...la, every: "once", on: "2026-12-01" }))).toBe("Dec 1 09:00 AM PST");
    expect(whenShort(job({ ...la, next_ms: Date.UTC(2026, 6, 15, 16) }))).toBe("09:00 AM PDT");
    expect(whenShort(job({ ...la, next_ms: Date.UTC(2026, 11, 1, 17) }))).toBe("09:00 AM PST");
    expect(whenSaid(job({ ...la, every: "once", on: "2026-07-15" }))).toBe("once, Jul 15 at 09:00 AM PDT");
  });

  it("is On tap for a job with no clock, and a clause of a sentence in the button's name", () => {
    expect(whenShort(job({ trigger: "tap" }))).toBe("On tap");
    expect(whenSaid(job({ trigger: "tap" }))).toBe("on tap");
    expect(whenSaid(job())).toBe("every day at 03:00 AM");
    expect(whenSaid(job({ every: "week", on: "sun", at: "07:00" }))).toBe("Sundays at 07:00 AM");
  });
});

describe("a row's dot and line", () => {
  const ran = { last_status: "ok", last_reason: "3 facts merged" };

  it("says what the job does while nothing needs saying, and draws a quiet dot once it has run and a ring before", () => {
    expect(rowState(job(ran), false, 0)).toEqual({ dot: "ok", line: "Tidies what it remembers", tone: "plain" });
    expect(rowState(job(), false, 0)).toEqual({ dot: "never", line: "Tidies what it remembers", tone: "plain" });
  });

  it("turns the line into the reason in red for a failure, and into a step waiting in amber, which outranks a past failure", () => {
    const failed = rowState(job({ last_status: "failed", last_reason: "the model did not answer" }), false, 0);
    expect(failed).toMatchObject({ dot: "failed", tone: "stop" });
    expect(failed.line).toMatch(/^Failed: /);
    expect(rowState(job(ran), false, 2)).toEqual({ dot: "wait", line: "2 waiting for your OK", tone: "signal" });
    expect(rowState(job({ last_status: "failed", last_reason: "x" }), false, 1).dot).toBe("wait");
  });

  it("says a run that is going, ahead of anything else", () => {
    expect(rowState(job({ last_status: "failed", last_reason: "x" }), true, 1)).toEqual({ dot: "running", line: "Running…", tone: "plain" });
  });

  it("draws no dot for a job that is off, and for a task that is off says what switching it on agrees to", () => {
    expect(rowState(job({ enabled: false, ...ran }), false, 0)).toEqual({ dot: "off", line: "Tidies what it remembers", tone: "plain" });
    expect(rowState(job({ enabled: false, authored: true, budget_usd: 0.5 }), false, 0).line).toBe("$0.50 a run when on");
    expect(rowState(job({ enabled: false, authored: true, budget_usd: 0 }), false, 0).line).toBe("$0.00 · local a run when on");
  });

  it("draws no dot for a job with no clock, whatever its last run said", () => {
    expect(rowState(job({ trigger: "tap", enabled: false }), false, 0).dot).toBe("none");
    expect(rowState(job({ trigger: "tap", enabled: false, ...ran }), false, 0)).toEqual({ dot: "none", line: "Tidies what it remembers", tone: "plain" });
  });
});

describe("the count the header and a shut group say", () => {
  it("counts the jobs that have a clock, how many are on, and which of those failed their last run", () => {
    const bad = job({ name: "analyst", last_status: "failed", last_reason: "no" });
    const all = [job(), job({ name: "off", enabled: false }), bad, job({ name: "ping", trigger: "tap", enabled: false })];
    expect(counts(all)).toEqual({ on: 2, total: 3, failed: [bad] });
  });

  it("does not call a job that is off failed for what it did before it was switched off", () => {
    expect(counts([job({ enabled: false, last_status: "failed", last_reason: "no" })]).failed).toEqual([]);
  });
});

describe("a stored time of day", () => {
  it("is said in the app's own clock, as the runs and the next run beside it are, and a PM time says so", () => {
    expect(whenShort(job({ at: "17:30" }))).toBe("05:30 PM");
    expect(whenSaid(job({ every: "weekday", at: "00:05" }))).toBe("weekdays at 12:05 AM");
    expect(whenShort(job({ at: "soon" }))).toBe("soon");
  });
});
