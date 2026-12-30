/* The theme is each browser's own: light, dark, or (no choice made) the system's.
 *
 * It is kept in this browser (`localStorage`, `oa.theme`) and never sent to the server, so a tap on a laptop does not recolour a phone whose system is dark, and a browser that
 * has chosen nothing follows its system. The two served pages put the saved choice on `<html>` before their first paint (`core/surfaces/chrome.py::THEME_SCRIPT`, which spells
 * this key); `applyStoredTheme` does the same for a page the dev server serves, and for a theme another tab of this browser changed. */
export const THEME_KEY = "oa.theme";

export type Theme = "light" | "dark";
const isTheme = (value: unknown): value is Theme => value === "light" || value === "dark";

/** The choice this browser saved, or null for "System". A browser that will not say (private window, blocked storage) has made none. */
export function storedTheme(): Theme | null {
  try {
    const value = localStorage.getItem(THEME_KEY);
    return isTheme(value) ? value : null;
  } catch { return null; }
}

/** The browser's own bar matches the console's theme: a choice paints both `theme-color` metas its colour; "System" gives each back its own (`--bg`, light and dark). */
const BAR: Record<Theme, string> = { light: "#F5F5F7", dark: "#0C0C0E" };
function paintBar(theme: Theme | null) {
  document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]').forEach((meta) => {
    meta.content = theme ? BAR[theme] : BAR[(meta.media ?? "").includes("dark") ? "dark" : "light"];
  });
}

/** Put a choice on `<html>` at once, and keep it in this browser; null takes the attribute off and forgets the choice, so the system's theme shows. */
export function applyTheme(value: string | null) {
  const theme = isTheme(value) ? value : null;
  if (theme) document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
  paintBar(theme);
  try {
    if (theme) localStorage.setItem(THEME_KEY, theme);
    else localStorage.removeItem(THEME_KEY);
  } catch { /* a browser that keeps nothing still shows the choice until the page is left */ }
}

/** The saved choice onto `<html>` without saving anything: at start, and when another tab of this browser changes it. */
export function applyStoredTheme() {
  const theme = storedTheme();
  if (theme) document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
  paintBar(theme);
}

/** Follow another tab: its choice is this tab's too. Returns the way to stop. */
export function followOtherTabs(): () => void {
  const on = (event: StorageEvent) => { if (event.key === THEME_KEY || event.key === null) applyStoredTheme(); };
  window.addEventListener("storage", on);
  return () => window.removeEventListener("storage", on);
}
