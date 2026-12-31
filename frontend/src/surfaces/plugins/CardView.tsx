/* The install card, read top to bottom (`docs/specs/plugins.md`): the plugin and where it comes from, what it can and cannot do, the tier and
 * its rule, then the rows a tier asks the owner to open: Hosts, Secrets, Folders and Tools, each with a summary of what is behind it. Every value is the card's own, drawn as text (`Shown`: a character that
 * acts is written out) and never cut: a card the owner approves shows what it approves, and the publisher wrote it. */
import { Fragment, useState, type ReactNode } from "react";

import type { CardSkill, CardTool, PluginCard } from "../../contract/wire";
import { Icon } from "../../kernel/ui/Icon";
import { PluginAvatar } from "../../kernel/ui/PluginAvatar";
import { Shown } from "../../kernel/ui/Shown";
import { Field } from "../../kernel/ui/Field";
import { Fold, Pill, Seg } from "../../kernel/ui/kit";
import { Bars } from "../../kernel/ui/Tier";
import { DIRECTION_WORDS, grewSince, HID, HIGH_TIER, INFERRED, LEG_WORDS, LEG_TITLES, POSTURE, runLine, SAYS_OF_ITSELF, skillLine, secretLabel, sourceLine, titleOf, TOKEN_NOTE, toolTitle, UNCHECKED, UNCHECKED_WHY, unchecked, askOnlyLine, POSITIONS, POSITIONS_ASK_OR_OFF, POSITIONS_LEGEND } from "./words";
import { LanRows } from "./Lan";
import { SpaceBody, spaceItems } from "./Space";
import type { Posture } from "./types";

const SECTIONS = ["Space", "Hosts", "Secrets", "Folders", "Tools", "Skills"] as const;
type Section = (typeof SECTIONS)[number];
const LABEL = "m-0 text-meta font-semibold";
const MONO_LIST = "m-0 list-none p-0 font-mono text-meta text-fg break-all";

/** What each section holds, counted from the card: a section with nothing behind it is still a row, which says it is none, but Install never waits on it. */
const held = (card: PluginCard, s: Section): number => ({
  Space: card.space ? 1 : 0, Hosts: card.hosts.length + card.services.length + (card.lan?.length ?? 0), Secrets: card.secrets.length,
  Folders: card.update ? 0 : card.files.filter((f) => !f.many).length, Tools: card.tools.length, Skills: card.skills.length,
})[s];

/** The rows this card has. A space's card is its Space row alone; any other card has Hosts, Secrets, Folders and Tools, as the prototype's does, and Skills when it names some.
 *  A tier sets where they start and what Install waits for: low opens all of them and waits for none, medium folds them and waits for Hosts and Tools to be opened once,
 *  high folds them and waits for each that holds something. A space's own section starts open: it is the whole of that card. */
export function useSections(card: PluginCard) {
  const have: Section[] = SECTIONS.filter((s) => (card.space ? s === "Space" : s === "Skills" ? held(card, s) > 0 : s === "Folders" ? !card.update : s !== "Space"));
  const full = have.filter((s) => held(card, s) > 0);
  const starts = (s: Section) => s === "Space" || card.tier === "low";
  const waits: Section[] = card.tier === "high" ? full.filter((s) => s !== "Folders") : card.tier === "medium" ? full.filter((s) => s === "Hosts" || s === "Tools") : [];
  /* A token to paste, or a folder to pick, is the point of its section, so the section starts open, and open on first paint is seen. */
  const wantsToken = card.secrets.some((x) => x.kind === "token" && !x.held) && !card.update && !card.space;
  const opens = (s: Section) => starts(s) || (s === "Secrets" && wantsToken) || (s === "Folders" && held(card, s) > 0);
  const [open, setOpen] = useState<Record<string, boolean>>(() => Object.fromEntries(have.map((s) => [s, opens(s)])));
  const [seen, setSeen] = useState<ReadonlySet<string>>(() => new Set(have.filter(opens)));
  return {
    have, open: (s: Section) => open[s] ?? false,
    /** Whether Install waits on this section being opened, and whether it has been: the tick the prototype draws beside a section's summary. */
    ticked: (s: Section) => waits.includes(s) && seen.has(s),
    toggle: (s: Section, on: boolean) => { setOpen((o) => ({ ...o, [s]: on })); if (on) setSeen((x) => new Set(x).add(s)); },
    /** The sections this card still wants opened before Install is live. */
    left: waits.filter((s) => !seen.has(s)),
  };
}

/** Each skill the package brings, whole: what Install grants is these bytes, so the card shows them rather than a name. */
function SkillTexts({ skills }: { skills: CardSkill[] }) {
  return (
    <ul aria-label="skills" className="m-0 flex list-none flex-col gap-3 p-0">
      {skills.map((s) => (
        <li key={s.name} className="flex min-w-0 flex-col gap-1">
          <p className="m-0 font-mono text-meta text-fg [overflow-wrap:anywhere]"><Shown text={s.name} />
            <span className="font-sans text-fg-dim">{` · ${skillLine(s)}`}</span></p>
          {s.text ? (
            <pre aria-label={`${s.name}: the skill as it would be added`} className="m-0 max-h-60 overflow-auto whitespace-pre-wrap rounded-in border border-line bg-surface-2 px-3 py-2 font-mono text-meta text-fg [overflow-wrap:anywhere]">
              <Shown text={s.text} lines />
            </pre>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

/** The owner's say over a card's tools: where each stands now, and the change of one. Absent where the card is a record, an update (which keeps the positions the
 *  owner gave) or a space. */
export type Switches = { at: (tool: CardTool) => Posture; set: (tool: CardTool, to: Posture) => void };

/** The token the owner pastes on an install card for each `token` secret the vault does not hold: what is typed (never sent until the install is taken, never drawn back). */
export type Tokens = { value: (name: string) => string; set: (name: string, value: string) => void };

function Tool({ tool, switches }: { tool: CardTool; switches?: Switches }) {
  const legs = Object.entries(tool.legs).filter(([, on]) => on).map(([leg]) => leg);
  return (
    <li className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
      <div className="min-w-0 flex-1 basis-[14rem]">
        {/* A PLAIN TITLE, and the tool's own name small under it: the owner reads what it does, and can still match the name the model will call. */}
        <p className="m-0 flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
          <b className="text-ui font-semibold text-fg [overflow-wrap:anywhere]"><Shown text={toolTitle(tool.name)} /></b>
          {switches ? null : <Pill outline title="Where it starts. You change it on the connector's page after you install.">{POSTURE[tool.default_posture] ?? tool.default_posture}</Pill>}
        </p>
        <p className="m-0 mt-0.5 min-w-0 break-words text-body text-fg-dim"><Shown text={tool.description} /></p>
        <p className="m-0 mt-0.5 flex flex-wrap items-baseline gap-x-2 text-micro text-fg-dimmer">
          <span className="font-mono [overflow-wrap:anywhere]"><Shown text={tool.name} /></span>
          <span><Shown text={tool.source} /></span>
          {tool.hid ? <span>{HID}</span> : null}
          {tool.ask_only ? <span data-testid="asks-always">{askOnlyLine(tool)}</span> : null}
          {legs.map((leg) => <span key={leg} title={LEG_TITLES[leg]}>{LEG_WORDS[leg] ?? leg}</span>)}
        </p>
      </div>
      {switches ? (
        <Seg radio small label={`${tool.name}: what happens when it is called`} value={switches.at(tool)}
          options={(tool.ask_only ? POSITIONS_ASK_OR_OFF : POSITIONS).map(({ key, label, hint }) => ({ key, label, hint }))} onChange={(to) => switches.set(tool, to)} />
      ) : null}
    </li>
  );
}

/** What a folded group says it holds: its count, and where its tools stand. */
/** One line of what the plugin can do. The line that launches a package is said plainly, with the exact command behind Details. */
function CanLine({ line }: { line: string }) {
  const run = runLine(line);
  if (!run) return <Shown text={line} />;
  return (
    <>
      <Shown text={run.says} />
      <Fold label="Details" className="block">
        <p data-testid="run-command" className="m-0 mt-1 break-all font-mono text-meta text-fg-dim"><Shown text={run.command} /></p>
      </Fold>
    </>
  );
}

function startsAt(tools: CardTool[], at: (tool: CardTool) => string): string {
  const counts = new Map<string, number>();
  for (const t of tools) counts.set(at(t), (counts.get(at(t)) ?? 0) + 1);
  const words = [...counts].map(([p, n]) => (counts.size === 1 ? POSTURE[p] ?? p : `${n} ${POSTURE[p] ?? p}`));
  return words.join(", ");
}

function Tools({ tools, switches }: { tools: CardTool[]; switches?: Switches }) {
  const order = ["read", "write", "send"];
  const groups = [...new Set([...order, ...tools.map((t) => t.direction)])]
    .map((d) => [d, tools.filter((t) => t.direction === d)] as const).filter(([, list]) => list.length);
  const at = (t: CardTool) => switches?.at(t) ?? t.default_posture;
  return (
    <div className="flex flex-col gap-3">
      <p className="m-0 text-meta text-fg-dimmer">
        {`Grouped by what a tool does. The descriptions are the server's own words.${switches ? ` ${POSITIONS_LEGEND}.` : ""}`}
      </p>
      {groups.map(([direction, list]) => {
        const rows = <ul aria-label={`${direction} tools`} className="m-0 flex list-none flex-col gap-3 p-0">{list.map((t) => <Tool key={t.name} tool={t} switches={switches} />)}</ul>;
        return list.length > 8 ? (
          <Fold key={direction} label={`${list.length} ${(DIRECTION_WORDS[direction] ?? direction).toLowerCase()} · ${startsAt(list, at)}`} labelClassName="text-ui font-medium text-fg hover:underline">{rows}</Fold>
        ) : (
          <div key={direction}><h4 className={`${LABEL} mb-1 text-fg-dim`}>{`${DIRECTION_WORDS[direction] ?? direction} · ${list.length}`}</h4>{rows}</div>
        );
      })}
    </div>
  );
}

function Hosts({ card }: { card: PluginCard }) {
  return (
    <div className="flex flex-col gap-2">
      {card.hosts.length ? <ul aria-label="hosts" className={MONO_LIST}>{card.hosts.map((h) => <li key={h}><Shown text={h} /></li>)}</ul> : null}
      {card.lan?.length ? <LanRows entries={card.lan} /> : null}
      {card.services.map((s) => (
        <div key={s.provider}>
          <p className="m-0 text-meta text-fg-dim"><Shown text={`${s.provider} · the scopes it asks for`} /></p>
          <ul aria-label={`${s.provider} scopes`} className={MONO_LIST}>{s.scopes.map((scope) => <li key={scope}><Shown text={scope} /></li>)}</ul>
        </div>
      ))}
    </div>
  );
}

/** A secret the vault did not answer for is not checked, never missing. */
function secretWords(s: PluginCard["secrets"][number]): string {
  if (s.kind === "oauth") return s.held ? "already connected" : "you sign in after you install";
  return "held in the vault, a file in the sandbox";
}

function Rows({ items, label }: { items: [string, string][]; label: string }) {
  return (
    <ul aria-label={label} className="m-0 flex list-none flex-col gap-1 p-0">
      {items.map(([name, words]) => (
        <li key={name} className="break-words"><span className="font-mono text-ui text-fg break-all"><Shown text={name} /></span><span className="text-meta text-fg-dim">{` · ${words}`}</span></li>
      ))}
    </ul>
  );
}

/** One row of the card: the title, what is behind it in a few words, and a body it opens. The chevron is entry 9's, and it names the state by where it points. */
function Section({ label, summary, open, ticked, onOpenChange, children }: {
  label: string; summary: string; open: boolean; ticked?: boolean; onOpenChange: (on: boolean) => void; children: ReactNode;
}) {
  return (
    <div className="border-t border-line">
      <button type="button" aria-expanded={open} onClick={() => onOpenChange(!open)}
        className="-mx-2 flex w-[calc(100%+1rem)] cursor-pointer items-center gap-3 rounded-in px-2 py-3 text-left text-ui font-semibold text-fg hover:bg-surface-2">
        <span aria-hidden="true" data-open={open} className="chevron-turn inline-flex shrink-0 text-fg-dim"><Icon name="chevron-down" size={14} /></span>
        <span>{label}</span>{" "}
        <span className="ml-auto inline-flex min-w-0 items-center gap-2 text-body font-normal text-fg-dim">
          {summary}
          {ticked ? <span className="inline-flex shrink-0 items-center text-here" title="Opened"><Icon name="check" size={14} /><span className="sr-only">opened</span></span> : null}
        </span>
      </button>
      <div hidden={!open} className="pb-3">{children}</div>
    </div>
  );
}

/** The Folders row of a card that asks for one: what it says it holds, and the picker behind it. */
export type Folders = { summary: string; body: ReactNode };

export function CardView({ card, eyebrow, signal, sections, switches, tokens, folders, children }: {
  card: PluginCard; eyebrow: string; signal?: boolean; sections: ReturnType<typeof useSections>; switches?: Switches; tokens?: Tokens; folders?: Folders; children?: ReactNode;
}) {
  const none = (words: string) => <p className="m-0 text-body text-fg-dim">{words}</p>;
  const body: Record<Section, ReactNode> = {
    Space: card.space ? <SpaceBody space={card.space} /> : null,
    Tools: card.tools.length ? <Tools tools={card.tools} switches={switches} /> : none("None."),
    Hosts: held(card, "Hosts") ? <Hosts card={card} /> : none("None. It can't reach the internet."),
    Folders: folders?.body ?? (held(card, "Folders")
      ? <ul aria-label="folders" className={MONO_LIST}>{card.files.filter((f) => !f.many).map((f) => <li key={f.path}><Shown text={`${f.path} · ${f.mode === "rw" ? "read-write" : "read-only"}`} /></li>)}</ul>
      : none("None.")),
    Secrets: !card.secrets.length ? none("None.") : (
      <div className="flex flex-col gap-3">
        <Rows label="secrets" items={card.secrets.filter((s) => !tokens || s.kind !== "token" || s.held).map((s) => [secretLabel(s), secretWords(s)])} />
        {tokens ? card.secrets.filter((s) => s.kind === "token" && !s.held).map((s) => (
          <Field key={s.name} label={secretLabel(s)} type="password" mono autoComplete="off" placeholder={s.label ? undefined : "Paste token"} hint={s.help ?? TOKEN_NOTE}
            value={tokens.value(s.name)} onChange={(e) => tokens.set(s.name, e.target.value)} />
        )) : null}
      </div>
    ),
    Skills: <SkillTexts skills={card.skills} />,
  };
  /* What each row says of itself, as the prototype's do: "2 named", "Google sign-in", "1 folder", "46 · 19 ask first". */
  const summary = (s: Section): string => {
    const named = card.hosts.length + (card.lan?.length ?? 0);
    const tokens = card.secrets.filter((x) => x.kind !== "oauth").length;
    return ({
      Space: card.space ? `${spaceItems(card.space)} widget${spaceItems(card.space) === 1 ? "" : "s"}` : "none",
      Hosts: named ? `${named} named` : "none",
      Secrets: !card.secrets.length ? "none" : card.secrets.some((x) => x.kind === "oauth") ? "Google sign-in" : `${tokens} token${tokens === 1 ? "" : "s"}`,
      Folders: folders?.summary ?? (held(card, "Folders") ? `${held(card, "Folders")} folder${held(card, "Folders") === 1 ? "" : "s"}` : "none"),
      Tools: `${card.tools.length} · ${card.tools.filter((t) => (switches ? switches.at(t) : t.default_posture) === "ask").length} ask first`,
      Skills: `${card.skills.length} · instructions only`,
    })[s];
  };
  return (
    <div className="flex flex-col gap-4">
      <div className="flex min-w-0 items-start gap-4">
        <PluginAvatar name={titleOf(card.name)} large />
        <div className="min-w-0">
          <p className={`${LABEL} ${signal ? "text-signal" : "text-fg-dim"}`}>{eyebrow}</p>
          <h2 className="m-0 mt-1 text-lead font-semibold text-fg"><Shown text={card.space ? card.space.title : titleOf(card.name)} /></h2>
          <p className="m-0 mt-1 text-meta text-fg-dim break-all"><Shown text={sourceLine(card)} /></p>
        </div>
      </div>
      {unchecked(card) ? (
        <div role="note" className="flex items-start gap-3 rounded-m border border-line-hi bg-surface-2 px-4 py-3 text-ui text-fg">
          <Icon name="alert" size={16} className="mt-0.5 shrink-0 text-fg" />
          <p className="m-0 min-w-0"><b>{UNCHECKED}</b>{` ${UNCHECKED_WHY[card.inferred.length ? "inferred" : "plain"]}`}</p>
        </div>
      ) : null}
      {/* The plugin's own words, in quotes and below the banner, so they are not read as this console's. */}
      {card.summary ? <p className="m-0 min-w-0 break-words text-ui text-fg-dim">{`${SAYS_OF_ITSELF} \u201c`}<Shown text={card.summary} />{"\u201d"}</p> : null}
      {card.update ? (
        <div className="min-w-0 border-l-2 border-signal pl-3">
          <h3 className={`${LABEL} text-signal`}>{grewSince(card.update.from)}</h3>
          <ul aria-label="what grew" className="m-0 mt-1 flex list-none flex-col gap-1 p-0 text-body text-fg">
            {card.update.grown.map((line, i) => <li key={i} className="break-words"><Shown text={line.charAt(0).toUpperCase() + line.slice(1)} /></li>)}
          </ul>
        </div>
      ) : null}
      {/* What it can and cannot do, one line each with its mark, as the prototype's `canline`: no headings, since the marks say which is which. */}
      <div className="grid grid-cols-[auto_1fr] items-baseline gap-x-2.5 gap-y-1.5 text-ui text-fg">
        {card.can.map((line, i) => (
          <Fragment key={`can${i}`}>
            <Icon name="check" size={12} className={`text-fg-dim ${runLine(line) ? "mt-[0.4375rem] self-start" : "self-center"}`} />
            <span className="min-w-0 break-words"><span className="sr-only">Can: </span><CanLine line={line} /></span>
          </Fragment>
        ))}
        {card.cant.map((line, i) => (
          <Fragment key={`cant${i}`}>
            <Icon name="close" size={12} className="self-center text-fg-dim" />
            <span className="min-w-0 break-words"><span className="sr-only">Cannot: </span><Shown text={line} /></span>
          </Fragment>
        ))}
      </div>
      <div>
        <p className="m-0 flex items-center gap-2 text-ui text-fg"><Bars tier={card.tier} />{`${titleOf(card.tier)} · ${card.tier_reason}`}</p>
        {card.inferred.length ? (<>
          <p className="m-0 mt-1 text-meta text-fg-dim">{INFERRED}</p>
          <p className="m-0 font-mono text-meta text-fg-dim">{`inferred: ${card.inferred.join(", ")}`}</p>
        </>) : null}
        {card.tier === "high" ? <p className="m-0 mt-1 text-meta text-fg-dim">{HIGH_TIER}</p> : null}
      </div>
      <div>
        {sections.have.map((s) => (
          <Section key={s} label={s} summary={summary(s)} open={sections.open(s)} ticked={sections.ticked(s)} onOpenChange={(on) => sections.toggle(s, on)}>{body[s]}</Section>
        ))}
      </div>
      {children}
      {/* The exact digests, whole, one tap down: they are what the fingerprint of this card binds, for a person who compares them, and no part of what a plain card says. */}
      <Fold label="Exact versions">
        <p className="m-0 mt-2 font-mono text-micro text-fg-dimmer break-all">
          {`spec ${card.spec_digest}${card.image.digest ? ` · image ${card.image.digest}` : ""}`}
        </p>
      </Fold>
    </div>
  );
}
