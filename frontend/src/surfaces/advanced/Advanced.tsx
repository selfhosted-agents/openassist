/* Advanced: the one door for everything that looks under the hood (the prototype's `#/advanced`). Five cards: System view, the Map, History, Trace and How it works. History holds
 * every log (tool calls, chats and runs, the full record, the keys' record) and How it works holds the agents, so what were six cards of logs and agents are two. Nothing else links to
 * them from the everyday pages, so a person who never opens this never meets the plumbing.
 *
 * Trace is one answer step by step, so its card goes to the newest conversation's trace (`GET /sessions`, the most recent first), and to the chat list while there is none. */
import { Link } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { Icon, type IconName } from "../../kernel/ui/Icon";
import { Page } from "../../kernel/ui/kit";
import { SetUpOnComputer } from "../../kernel/ui/SetUpOnComputer";

type Card = { to: string; icon: IconName; title: string; line: string };

function Tile({ to, icon, title, line }: Card) {
  return (
    <Link to={to} data-testid="advanced-card"
      className="card card-lift flex flex-col gap-1.5 px-4 py-3.5 text-fg no-underline">
      <b className="flex items-center gap-2 text-lead font-[650]"><Icon name={icon} size={16} />{title}</b>
      <span className="text-body text-fg-dim">{line}</span>
    </Link>
  );
}

export default function Advanced() {
  /* The newest conversation anyone spoke in, for the Trace card. A read that fails leaves the card pointing at the chat list. */
  const latest = useResource<{ id: string }[]>(() => api<{ id: string }[]>("/sessions?spoken_in=true&overhead=false&limit=1"), []);
  const last = Array.isArray(latest.data) ? latest.data[0]?.id : undefined;
  const cards: Card[] = [
    { to: "/overview", icon: "pulse", title: "System view", line: "What it is doing right now, and what it may reach" },
    { to: "/grounds", icon: "grounds", title: "Map", line: "Your spaces and connectors at a glance" },
    { to: "/activity", icon: "activity", title: "Activity", line: "Every chat, tool call and use of a key, and what you allowed" },
    { to: last ? `/chat/${encodeURIComponent(last)}/trace` : "/chat", icon: "layers", title: "Trace", line: "One answer, step by step" },
    { to: "/security", icon: "security", title: "How it works", line: "The walls, who works for you, and what each may touch" },
  ];
  return (
    <Page title="Advanced" subtitle="For when you want to look under the hood.">
      <SetUpOnComputer className="mb-3" to="/overview" what="The System view, the Map and Trace are wide pages, best read there." />
      <div className="grid grid-cols-[repeat(auto-fill,minmax(14.5rem,1fr))] gap-3">
        {cards.map((card) => <Tile key={card.to} {...card} />)}
      </div>
    </Page>
  );
}
