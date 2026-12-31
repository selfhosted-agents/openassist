/* The "now" line drawn: its pieces through `Shown`, because a tool's name, a card's title and a claim all came from outside and none may act as markup. A bare tool name is
 * the one piece in mono, as a step draws it. */
import type { Line } from "../lib/nowline";
import { Shown } from "./Shown";

export function NowLine({ line }: { line: Line }) {
  return (
    <>
      {line.map((part, i) => (part.mono
        ? <span key={i} className="font-mono"><Shown text={part.text} /></span>
        : <Shown key={i} text={part.text} />))}
    </>
  );
}
