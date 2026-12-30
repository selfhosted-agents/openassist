/* What an empty block says it needs, and the control that supplies it. A block never sits blank: a read that is off says which plugin to add, or which tool to turn on, and
 * offers that; a feed with no rows says what would fill it and offers the way there. The sentence of a read that is off is the plugin side's own (`reads.standing`), so it is
 * kept when the plugin is installed (the fix is then a position on the plugin's page) and replaced only when the plugin is not there at all. */
import type { SpaceFeedName, SpaceRow, SpaceRule } from "../../contract/wire";
import { clock } from "../../kernel/ui/clock";
import { Button } from "../../kernel/ui/kit";
import type { Fill } from "../../kernel/ui/SpaceBlock";
import type { Plugins } from "./known";
import { FILL } from "./words";

/** What would turn a rule that is off back on. None for a rule that is not off. `missing` is the blocks route's word for the plugins that are not installed at all: a plugin that is
 *  installed with the tool at Ask or Off keeps the plugin side's own sentence, and the fix is the position on its page. */
export function ruleFix(rule: SpaceRule, plugins: Plugins, missing: readonly string[]): Fill | undefined {
  if (rule.state !== "off" || !plugins.ready) return undefined;
  const known = plugins.of(rule.plugin);
  if (!missing.includes(rule.plugin)) {
    return { says: rule.says, action: <Button size="xs" to={`/plugins/${encodeURIComponent(rule.plugin)}`}>{FILL.open(known.title)}</Button> };
  }
  if (known.checked) {
    return { says: FILL.notAdded(known.title), tag: FILL.tag, action: <Button size="xs" busy={plugins.starting === rule.plugin} onClick={() => plugins.start(rule.plugin)}>{FILL.add(known.title)}</Button> };
  }
  return { says: FILL.notListed(known.title), tag: FILL.tag, action: <Button size="xs" to="/plugins">{FILL.open("Connectors")}</Button> };
}

/** What a read that failed (or whose latest run failed, beside older data) says and offers: the console names the cause (`rule.why`) and the page words it with the plugin's name, with the one tap
 *  that fixes it where a page holds one. The sentence the room answered with is never drawn; for a room that would not start, the broker's own words (`rule.reason`) follow the cause. None for a rule that did not fail. */
export function ruleBroke(rule: SpaceRule, plugins: Plugins, retry?: Retry): Fill | undefined {
  if (rule.state !== "failed" && rule.state !== "stale") return undefined;
  const title = plugins.of(rule.plugin).title;
  const why = rule.why ?? "other";
  /* A cause the owner mends (a sign-in, a key) is one line and its one button, with no clock: retrying cannot mend it. A rule the console put off waits for its time (`retry_at`),
   * said in the clock the rest of the page uses; the owner can have it read at the next pass, and until it is, it says so. */
  const owners = why === "signed_out" || why === "refused";
  const rearmed = rule.state === "failed" && rule.retry_at === null;
  const after = owners ? "" : rule.retry_at ? FILL.retry(clock(rule.retry_at)) : rearmed ? FILL.retrying : FILL.retryOwn;
  const reason = why === "not_started" && rule.reason ? ` ${rule.reason}${/[.!?]$/.test(rule.reason) ? "" : "."}` : "";
  const says = `${FILL.broke[why](title)}${reason}${after ? ` ${after}` : ""}`;
  if (why === "signed_out") return { says, action: <Button size="xs" to={`/plugins/${encodeURIComponent(rule.plugin)}`}>{FILL.open(title)}</Button> };
  if (why === "refused") return { says, action: <Button size="xs" to="/vault">{FILL.openVault}</Button> };
  if (rule.state === "failed" && rule.retry_at && retry) {
    return { says, action: <Button size="xs" busy={retry.busy === rule.id} onClick={() => retry.run(rule.id)}>{FILL.tryAgain}</Button> };
  }
  return { says };
}

/** What a failed tile's Try again does: `run` asks for the rule to be read at the next pass, `busy` is the rule it is asking for. */
export type Retry = { run: (rule: string) => void; busy: string | null };

/** What a feed with no rows says and offers. */
export function feedFill(feed: SpaceFeedName, row: SpaceRow, title: string, chat: { start: () => void; busy: boolean }): Fill | undefined {
  if (feed === "chats") {
    return { ...FILL.chats, action: <Button size="xs" busy={chat.busy} onClick={() => chat.start()}>{`New chat in ${title}`}</Button> };
  }
  if (feed === "memory") {
    const say = FILL.memory(row.memory.area);
    return { says: say.says, action: <Button size="xs" to={`/spaces/${encodeURIComponent(row.name)}/memory`}>{say.action}</Button> };
  }
  if (feed === "tasks") return { says: FILL.tasks.says, action: <Button size="xs" to="/tasks">{FILL.tasks.action}</Button> };
  return undefined;
}
