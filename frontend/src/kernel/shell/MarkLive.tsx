/* THE ONE POLITE LIVE REGION of the mark, visually hidden, beside it. What goes into it, and when, is `lib/markspeech`. It is one element for the life of the tab: a region that is added to
 * the page with its words already in it is often not read, so each message empties it first and puts the words in a moment later, which also makes a message that repeats the last a change. */
import { useEffect, useRef, useState } from "react";

import type { MarkState } from "../lib/markstate";
import { speak, type Heard } from "../lib/markspeech";

export const BACK_ONLINE = "Back online";

/** How long the region sits empty before its words go in. */
export const EMPTY_MS = 60;

export function MarkLive({ state, said, onChat }: {
  state: MarkState;
  /** The now line, whole: what is spoken on entering a state that speaks. */
  said: string;
  /** The page is the chat of the turn the mark is watching. */
  onChat: boolean;
}) {
  const heard = useRef<Heard>({ state: "rest", spoke: 0 });
  const [text, setText] = useState("");
  const timer = useRef(0);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  useEffect(() => {
    const { say, next } = speak(heard.current, state, Date.now(), onChat);
    heard.current = next;
    if (!say) return;
    window.clearTimeout(timer.current);
    setText("");
    const words = say === "back" ? BACK_ONLINE : said;
    timer.current = window.setTimeout(() => setText(words), EMPTY_MS);
  }, [state, said, onChat]);
  return <div role="status" aria-live="polite" data-testid="mark-live" className="sr-only">{text}</div>;
}
