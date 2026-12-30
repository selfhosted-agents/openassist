/* WHICH PLUGINS THIS CHAT USES, one line in the composer's foot, and on a phone, which has no foot, in the mode sheet: its space's and the
 * ones that work in every chat, as the run is offered them (`kernel/lib/chatPlugins.ts`), and that another space's plugin asks first. In a space it opens the
 * space's Plugins tab, where a plugin is set for every chat. Spaces that could not be read turn every chat's plugins off, and the line says so. Nothing while
 * it loads, when no plugin is installed, or when the read failed otherwise: the run itself says what it was offered. */
import { Link } from "react-router-dom";

import { pluginsLine, useChatPlugins } from "../../kernel/lib/chatPlugins";

export function PluginsHere({ space }: { space: string | null }) {
  const read = useChatPlugins(space);
  const line = read.data && !read.error ? pluginsLine(read.data) : null;
  if (!line) return null;
  return space ? (
    <Link data-testid="plugins-here" to={`/spaces/${encodeURIComponent(space)}/plugins`} title="Which connectors chats in this space use"
      className="text-fg-dimmer no-underline hover:underline">{line}</Link>
  ) : <span data-testid="plugins-here">{line}</span>;
}
