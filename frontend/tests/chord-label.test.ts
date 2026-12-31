/* What the screen calls a chord's modifier: ⌘ on Apple's systems, Ctrl on Windows, Linux and the rest (`kernel/shell/chordLabel.ts`). */
import { afterEach, describe, expect, it, vi } from "vitest";
import { chordLabel } from "../src/kernel/shell/chordLabel";

/** The browser says `platform` (every browser) and, where it has one, `userAgentData.platform` (Chromium). */
function on(platform: string, hint?: string) {
  vi.spyOn(navigator, "platform", "get").mockReturnValue(platform);
  if (hint !== undefined) Object.defineProperty(navigator, "userAgentData", { value: { platform: hint }, configurable: true });
}

afterEach(() => { Reflect.deleteProperty(navigator, "userAgentData"); });

describe("chordLabel", () => {
  it.each(["MacIntel", "iPhone", "iPad", "iPod touch"])("draws ⌘ on %s", (platform) => {
    on(platform);
    expect(chordLabel("K")).toBe("⌘K");
  });

  it.each(["Win32", "Win64", "Linux x86_64", "Linux armv8l", "CrOS", "FreeBSD amd64"])("draws Ctrl on %s", (platform) => {
    on(platform);
    expect(chordLabel("K")).toBe("Ctrl K");
  });

  it("draws Ctrl where the browser names no platform, the key every other keyboard has", () => {
    on("");
    expect(chordLabel("J")).toBe("Ctrl J");
  });

  it("reads userAgentData first where the browser has it: macOS says ⌘, Windows says Ctrl, whatever `platform` says", () => {
    on("", "macOS");
    expect(chordLabel("K")).toBe("⌘K");
    on("MacIntel", "Windows");
    expect(chordLabel("K")).toBe("Ctrl K");
  });

  it("falls back to `platform` when userAgentData names nothing", () => {
    on("Win32", "");
    expect(chordLabel(",")).toBe("Ctrl ,");
  });

  it("is read at each call, so a platform that changes is seen", () => {
    on("Win32");
    expect(chordLabel("K")).toBe("Ctrl K");
    on("MacIntel");
    expect(chordLabel("K")).toBe("⌘K");
  });
});
