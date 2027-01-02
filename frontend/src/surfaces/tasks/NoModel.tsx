/* The one line a task says when no model is able to run it: why, and the way to one. It sits by the switch, which cannot be turned on until a model can. */
import { Link } from "react-router-dom";

import { Shown } from "../../kernel/ui/Shown";

export function NoModel({ why, className = "" }: { why: string; className?: string }) {
  return (
    <p role="note" className={`m-0 text-meta text-signal ${className}`}>
      <Shown text={why} /> <Link to="/models" className="text-brand no-underline hover:underline">Models</Link>
    </p>
  );
}
