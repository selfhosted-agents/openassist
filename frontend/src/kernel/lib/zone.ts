/* The owner's time zone as a setting: its key, and the zone this browser reports. Settings › You and the first-run steps both read them. */

export const TZ_KEY = "assistant.tz";

/** This browser's zone, or "" when it cannot say. */
export const browserZone = (): string => {
  try { return Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch { return ""; }
};
