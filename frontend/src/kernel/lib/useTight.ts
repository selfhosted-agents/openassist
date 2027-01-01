/* Is the form this element sits in under `px` wide? For a control whose room is set by the panes beside it, not by the window: `useNarrow` reads the window, and a chat
 * column between the rail and the Chats pane is narrow in a window that is not. The form's width does not follow what is in it, so a control that changes shape on the
 * answer cannot flip back and forth. Without `ResizeObserver` (a test) it is false: the roomy shape. */
import { useCallback, useRef, useState } from "react";

export function useTight(px: number): [(node: HTMLElement | null) => void, boolean] {
  const [tight, setTight] = useState(false);
  const watching = useRef<ResizeObserver | null>(null);
  const ref = useCallback((node: HTMLElement | null) => {
    watching.current?.disconnect();
    watching.current = null;
    const form = node?.closest("form");
    if (!form || typeof ResizeObserver !== "function") return;
    const read = () => setTight(form.clientWidth > 0 && form.clientWidth < px);
    watching.current = new ResizeObserver(read);
    watching.current.observe(form);
    read();
  }, [px]);
  return [ref, tight];
}
