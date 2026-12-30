/* The templates the build ships (`GET /spaces/templates`), and the card the prototype draws for one: its tile, name, a line, and what it pre-picks as tags. On the
 * Spaces index and on Discover a card is a link that opens the New space page on it; on the New space page it is one of a radio group. */
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import type { SpaceTemplate } from "../../contract/wire";
import { api } from "../lib/api";
import { spaceIcon } from "../lib/spaces";
import { useResource } from "../lib/useResource";
import { SpaceTile } from "./SpaceTile";
import { Tag } from "./Tag";
import { Fold } from "./kit";

/** Spaces and Discover both draw the templates, so the card lives here and not in either surface. */
const SPACES = "/spaces";

export const useTemplates = () => useResource<SpaceTemplate[]>(() => api<SpaceTemplate[]>(`${SPACES}/templates`), []);

/** A template's name for the id a space carries; the id itself until the list has been read, or when the build no longer ships that template. */
export const templateName = (list: SpaceTemplate[] | null, id: string): string => list?.find((t) => t.id === id)?.name ?? id;

const CARD = "flex flex-col gap-2.5 rounded-l border-2 bg-surface p-[1.125rem] text-left no-underline [box-shadow:var(--shadow-1)] hover:[box-shadow:var(--shadow-2)]";

function Body({ template }: { template: SpaceTemplate }) {
  return (
    <>
      <SpaceTile icon={spaceIcon(template.icon)} />
      <h3 className="m-0 text-lead font-semibold text-fg">{template.name}</h3>
      <p className="m-0 text-body text-fg-dim">{template.blurb}</p>
      <div className="mt-auto flex flex-wrap gap-1">
        {template.picks.length ? template.picks.map((pick) => <Tag key={pick.name}>{pick.name}</Tag>) : <Tag>You pick</Tag>}
      </div>
    </>
  );
}

/** A template as a link that opens New space on it. */
export function TemplateLink({ template }: { template: SpaceTemplate }) {
  return <Link to={`${SPACES}/new?t=${encodeURIComponent(template.id)}`} className={`${CARD} border-transparent text-fg`}><Body template={template} /></Link>;
}

/** A template as one of a radio group. */
export function TemplateRadio({ template, on, onPick }: { template: SpaceTemplate; on: boolean; onPick: () => void }) {
  return (
    <button type="button" role="radio" aria-checked={on} onClick={onPick} className={`${CARD} cursor-pointer ${on ? "border-brand" : "border-transparent"}`}>
      <Body template={template} />
    </button>
  );
}

/** The homelab pack's templates: they bring plugins that need services on your own network, so they are folded under one group wherever templates are offered. */
export const TEMPLATE_PACK = {
  title: "Homelab pack",
  line: "These bring connectors that need services on your own network, such as a Proxmox server or a budgeting app. Without them they show nothing.",
  count: (n: number) => `${n} template${n === 1 ? "" : "s"}`,
};

/** The templates anyone can use, and those of the homelab pack. */
export const splitPack = (list: SpaceTemplate[]): [SpaceTemplate[], SpaceTemplate[]] => [list.filter((t) => !t.pack), list.filter((t) => Boolean(t.pack))];

/** The homelab pack's templates, folded under one group with the line that says what they need. Nothing when there are none. */
export function PackFold({ count, open, children }: { count: number; open?: boolean; children: ReactNode }) {
  if (!count) return null;
  return (
    <section aria-label={TEMPLATE_PACK.title} className="mt-4 flex flex-col gap-1">
      <Fold defaultOpen={open} testId="templates-homelab-pack" label={<span>{TEMPLATE_PACK.title} · {TEMPLATE_PACK.count(count)}</span>}
        labelClassName="text-body font-semibold text-fg hover:text-fg-dim">
        <div className="mt-3">{children}</div>
      </Fold>
      <p className="m-0 text-meta text-fg-dim">{TEMPLATE_PACK.line}</p>
    </section>
  );
}
