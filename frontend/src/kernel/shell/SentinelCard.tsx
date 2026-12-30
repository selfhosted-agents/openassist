/* The safety check's card at the foot of the rail, drawn ONLY WHEN IT IS IN TROUBLE: while the check answers there is nothing to say, and a status card that
 * is always on is furniture (the Sentinel status card in the normal state). It names the two states that matter, the check not answering
 * and its state not readable, and leads to How it works. Every word is `useSentinel`'s read; a state the read could not prove is never drawn as "on". */
import { Link } from "react-router-dom";

import { useSentinel } from "../lib/sentinel";

export function SentinelCard() {
  const s = useSentinel();
  if (s.state !== "silent" && s.state !== "unread") return null;
  const [head, line] = s.state === "silent"
    ? ["Safety check not answering", "connectors show what their files say"]
    : ["Safety check", "its state could not be read"];
  return (
    <Link to="/security" title="how every call reaches the model, and the sandboxes running now"
      className="mx-1 mt-2.5 grid gap-1 rounded-m bg-surface p-2.5 text-meta text-fg-dim no-underline shadow-rest
                 hover:shadow-[var(--shadow-2)]">
      <b className="flex items-center gap-2 font-semibold text-fg">
        <span aria-hidden="true" className={`size-2 shrink-0 rounded-pill ${s.state === "silent" ? "bg-stop" : "bg-fg-dimmer"}`} />{head}
      </b>
      <span>{line}</span>
    </Link>
  );
}
