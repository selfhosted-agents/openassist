/* WHICH PLUGINS A CHAT SEES (a chat in one space must not read another space's plugins), as the server reads the one rule a chat's run is offered by
 * (`GET /chat-plugins?space=`, `core/spaces/domain/reach.py`): its space's plugins and the ones that work in every chat, a plugin no space names among them.
 * Another space's plugin is only found, through tool_search, and a call to one asks the owner first, naming the space. The composer's line and a space's
 * Plugins tab both draw from this read, so neither says a plugin works where a chat would not be offered it. */
import { api, ApiError } from "./api";
import { useResource, type Resource } from "./useResource";

/** A plugin the chat sees: `own` its space names it, `every_chat` every chat sees it (no space names it, or `set`: the owner set it so). */
export type ChatPlugin = { name: string; title: string; own: boolean; every_chat: boolean; set: boolean };
/** Another space's plugin, and the titles of the spaces it is in. */
export type AwayPlugin = { name: string; title: string; spaces: string[] };
/** `unread` is the server's sentence when the spaces could not be read: no chat is offered any plugin then (`core/context/sources.py`). */
export type ChatPlugins = { space: string | null; title: string | null; here: ChatPlugin[]; away: AwayPlugin[]; unread?: string };

/** The read for a chat in `space` (null: in no space). `again` reads it once more when it moves. */
export function useChatPlugins(space: string | null, again: unknown = 0): Resource<ChatPlugins> {
  return useResource<ChatPlugins>(() => api<ChatPlugins>(space ? `/chat-plugins?space=${encodeURIComponent(space)}` : "/chat-plugins").then(whole, unreadable),
    [space, again]);
}

/** The read, or an error for an answer that is not one (an older server, a stand-in): a page then says nothing of it rather than half. */
function whole(read: ChatPlugins): ChatPlugins {
  if (!read || !Array.isArray(read.here) || !Array.isArray(read.away)) throw new Error("not an answer of /chat-plugins");
  return read;
}

/** Spaces that could not be read turn every chat's plugins off, and that is said, never left as a blank (the server's 503 `spaces_unreadable`). */
function unreadable(error: unknown): ChatPlugins {
  if (error instanceof ApiError && error.code === "spaces_unreadable") return { space: null, title: null, here: [], away: [], unread: error.message };
  throw error;
}

/** "A", "A and B", "A, B and C", and past `most` names "A, B, C and 2 more". */
export function named(titles: string[], most = 4): string {
  const shown = titles.length > most ? [...titles.slice(0, most - 1), `${titles.length - most + 1} more`] : titles;
  return shown.length < 2 ? shown.join("") : `${shown.slice(0, -1).join(", ")} and ${shown[shown.length - 1]}`;
}

/** What a page says when the spaces could not be read. */
export function offLine(unread: string): string {
  return `Connectors are off in every chat until this is fixed: ${unread.replace(/\.?$/, ".")}`;
}

/** The composer's one line: the plugins this chat uses, and that another space's asks first when there is one. Null when no plugin is installed. */
export function pluginsLine(read: ChatPlugins): string | null {
  if (read.unread) return offLine(read.unread);
  const here = read.here.map((plugin) => plugin.title);
  const asks = read.away.length ? " Another space's connector asks you first." : "";
  if (here.length) return `Connectors here: ${named(here)}.${asks}`;
  return read.away.length ? "No connectors here. A space's connectors work in its own chats, and ask you first anywhere else." : null;
}
