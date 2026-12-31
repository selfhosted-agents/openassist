/* WHAT THE SCREEN CALLS THE MODIFIER OF A CHORD, once. `hotkeys.ts` matches `mod` as either ⌘ or Ctrl, so every chord works on every
 * keyboard; only its label differs: ⌘ on a Mac, an iPad or an iPhone, Ctrl on Windows, Linux and the rest. Drawing ⌘K on a Windows keyboard
 * names a key it does not have.
 *
 * It asks what the KEYBOARD's platform is, not how wide the window is, so it lives in the shell: the one place `tests/repo/test_one_code_path.py`
 * lets a source ask. `userAgentData.platform` where the browser gives one (Chromium), else `navigator.platform` (every other: iPadOS in desktop
 * mode says MacIntel, which is right, since its keyboard has ⌘). Read at each call and never kept, so a test or a browser setting that changes
 * it is seen. An unknown platform gets Ctrl, the key every other keyboard has. */

const COMMAND_KEY = /^(mac|iphone|ipad|ipod|ios)/i;

function platform(): string {
  if (typeof navigator === "undefined") return "";
  const hint = (navigator as Navigator & { userAgentData?: { platform?: string } }).userAgentData?.platform;
  return hint || navigator.platform || "";
}

/** `⌘K` on Apple's systems, `Ctrl K` elsewhere: how a chord whose key is `key` is written on this screen. */
export function chordLabel(key: string): string {
  return COMMAND_KEY.test(platform()) ? `⌘${key}` : `Ctrl ${key}`;
}
