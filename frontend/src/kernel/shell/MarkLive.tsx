/* THE ONE POLITE LIVE REGION of the mark, visually hidden, beside it. What goes into it, and when, is `lib/markspeech`. */
import { useEffect, useRef, useState } from "react";

import type { MarkState } from "../lib/markstate";
import { speak, type Heard } from "../lib/markspeech";

export const BACK_ONLINE = "Back online";

export function MarkLive({ state, said, onChat }: {
  state: MarkState;
  /** The now line, whole: what is spoken on entering a state that speaks. */
  said: string;
  /** The page is the chat of the turn the mark is watching. */
  onChat: boolean;
}) {
  const heard = useRef<Heard>({ state: "rest", spoke: 0 });
  const [message, setMessage] = useState({ text: "", n: 0 });
  useEffect(() => {
    const { say, next } = speak(heard.current, state, Date.now(), onChat);
    heard.current = next;
    if (say) setMessage((was) => ({ text: say === "back" ? BACK_ONLINE : said, n: was.n + 1 }));
  }, [state, said, onChat]);
  return <div key={message.n} role="status" aria-live="polite" data-testid="mark-live" className="sr-only">{message.text}</div>;
}
