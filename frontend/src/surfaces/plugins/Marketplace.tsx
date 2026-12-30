/* `/plugins/marketplace`, the Plugins door's second tab and the ONE page a plugin is added from: what can be added, filtered by where it comes from, and one box that
 * searches the checked list and the MCP registry by name and takes a pasted package or GitHub address. The checked list is this build's own catalog; the registry is
 * searched by the console through the edge (`RegistryResults`); a package or a GitHub tag is typed with the pin the owner trusts (`AddSources`), on this page under its
 * own filter. Every Add starts an install that opens its own page and card; nothing installs from here. The whole of what was picked and typed is in the address
 * (`?source=`, `?q=`, `?url=`, `?repo=`, `?tag=`, `?sha256=`), so a refresh and Try again land on it as it was left, and an error is said here, beside what was typed.
 * The path along is Browse › Install › Scope › First use (`MarketSteps`). `/plugins/add` is the old address of this page (`Plugins.tsx`). */
import { useState } from "react";
import { Link, useLocation, useNavigate, useNavigationType, useSearchParams } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { Field } from "../../kernel/ui/Field";
import { Icon } from "../../kernel/ui/Icon";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Shown } from "../../kernel/ui/Shown";
import { Button, Fold } from "../../kernel/ui/kit";
import { Loaded } from "../../kernel/ui/State";
import { MARKET } from "./again";
import { MARKET as WORDS, inPack, PACK } from "./words";
import { GithubSource, LINE, LineSource, PackageSource, REPOSITORY } from "./AddSources";
import { CARDS, CheckedCard } from "./CheckedCard";
import { MarketSteps } from "./MarketSteps";
import { PluginsHead } from "./Plugins";
import { RegistryResults } from "./RegistryResults";
import type { Checked, Plugin } from "./types";

type Source = "checked" | "registry" | "line" | "package" | "github";

/** The filters, in the owner's words. */
const SOURCES: { key: Source; label: string }[] = [
  { key: "checked", label: "Checked list" },
  { key: "registry", label: "MCP registry" },
  { key: "line", label: "Server line" },
  { key: "package", label: "Packages" },
  { key: "github", label: "GitHub" },
];
/** The filters whose page is a form rather than a catalog: the box is theirs, so the search box is not drawn. */
const TYPED: Source[] = ["line", "package", "github"];

const CHIP = "inline-flex min-h-8 max-nav:min-h-11 cursor-pointer items-center rounded-pill border border-line bg-surface px-3.5 text-ui font-[550] text-fg-dim hover:text-fg "
  + "aria-pressed:border-fg aria-pressed:bg-fg aria-pressed:text-bg";

/** What the box holds when it is an address rather than a name: a GitHub repository (only with github.com, since `owner/name` is also how a registry name looks) or a
 *  package's https address. Neither is searched for: each is offered to its own form. */
function typedAddress(words: string): { kind: "github"; repo: string } | { kind: "package" } | null {
  const text = words.trim();
  if (/^(?:https:\/\/)?github\.com\//.test(text)) {
    const found = REPOSITORY.exec(text);
    return found ? { kind: "github", repo: `${found[1]}/${found[2]}` } : null;
  }
  return /^https?:\/\//.test(text) ? { kind: "package" } : null;
}

/** The sources, the box and what they find: the whole of the Marketplace's body. */
export function MarketplaceBody() {
  const approvals = useRevision("approvals");
  const checked = useResource<Checked[]>(() => api<Checked[]>("/plugins/checked"), [approvals]);
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const filter = SOURCES.find((s) => s.key === params.get("source"))?.key ?? null;
  const q = params.get("q") ?? "";
  /* THE BOX'S TEXT IS LOCAL STATE, copied to `?q=` as it changes. The router moves the address in a transition, and a box drawn from a transition's value loses its
   * caret and fast keys. An address the owner went to (a link, Back or Forward) brings its own words; this page's own copies are replaces and are not read back. */
  const location = useLocation();
  const how = useNavigationType();
  const [typed, setTyped] = useState(q);
  /* THE FILTER TAPPED LAST, for the same reason: a tap's address lands in a transition, and words typed before it lands were copied with the filter the page was drawn
   * with, so a tap on MCP registry then a fast "server" left `?q=server` and lost the filter. Each address that lands brings its own. */
  const [chosen, setChosen] = useState<Source | null>(filter);
  const [seen, setSeen] = useState(location.key);
  if (seen !== location.key) {
    setSeen(location.key);
    if (how !== "REPLACE" && q !== typed) setTyped(q);
    if (chosen !== filter) setChosen(filter);
  }
  const here = `${MARKET}${params.toString() ? `?${params}` : ""}`;
  const [starting, setStarting] = useState<string | null>(null);
  /* A pasted server line goes to its form and never into the address: an env value in it may be a secret. */
  const [line, setLine] = useState("");
  const [said, setSaid] = useState<string | null>(null);
  /* `again` is the address Try again brings the owner back to: this page as it is now, unless a typed form names one of its own. */
  const start = (source: string, again: string = here) => {
    setStarting(source);
    setSaid(null);
    api<{ job: string }>("/plugins/install", { method: "POST", body: { source } })
      .then(({ job }) => navigate(`/plugins/install/${encodeURIComponent(job)}`, { state: { again } }))
      .catch((e: unknown) => { setSaid(`Not started: ${errorText(e)}`); setStarting(null); });
  };
  const sending = { start, starting };
  /** A tap on a filter keeps the words in the box; a form's own fields come from `fields` (a pasted address handed to its form). */
  const pick = (key: Source | null, fields: Record<string, string> = {}) => {
    setSaid(null);
    setChosen(key);
    const next: Record<string, string> = { ...(key ? { source: key } : {}), ...(typed && !(key && TYPED.includes(key)) ? { q: typed } : {}), ...fields };
    setParams(next, { replace: true });
  };
  const type = (words: string) => {
    if (LINE.test(words)) {
      setLine(words);
      setTyped("");
      setChosen("line");
      setParams({ source: "line" }, { replace: true });
      return;
    }
    setTyped(words);
    setParams({ ...(chosen ? { source: chosen } : {}), ...(words ? { q: words } : {}) }, { replace: true });
  };
  const typedForm = filter !== null && TYPED.includes(filter);
  const address = typedAddress(typed);
  const needle = address ? "" : typed.trim().toLowerCase();
  const registry = !typedForm && filter !== "checked" && !address;
  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <div role="group" aria-label="Where connectors come from" className="flex flex-wrap items-center gap-2">
          <button type="button" aria-pressed={filter === null} onClick={() => pick(null)} className={CHIP}>All</button>
          {SOURCES.map((s) => (
            <button key={s.key} type="button" aria-pressed={filter === s.key} onClick={() => pick(filter === s.key ? null : s.key)} className={CHIP}>{s.label}</button>
          ))}
        </div>
        {typedForm ? null : (
          <Field type="search" label="Search connectors" labelHidden placeholder={WORDS.search} className="ml-auto min-w-[14rem] max-w-[22.5rem] flex-1"
            spellCheck={false} autoComplete="off" value={typed} onChange={(e) => type(e.target.value)} />
        )}
      </div>
      <MarketSteps at="Browse" />
      {typedForm ? null : <Said text={said} bad />}
      {address ? (
        <section aria-label="What you pasted" className="flex flex-wrap items-center justify-between gap-3 rounded-l border border-line bg-surface-2 p-4">
          <span className="min-w-0 text-body text-fg [overflow-wrap:anywhere]">
            <Shown text={address.kind === "github" ? WORDS.typed.github(address.repo) : WORDS.typed.package} />
          </span>
          <Button size="xs" onClick={() => (address.kind === "github" ? pick("github", { repo: address.repo }) : pick("package", { url: typed.trim() }))}>
            {address.kind === "github" ? WORDS.typed.toGithub : WORDS.typed.toPackage}
          </Button>
        </section>
      ) : null}
      {filter === "line" ? (
        <><p className="m-0 text-meta text-fg-dim">{WORDS.lineHint}</p><LineSource key={line} {...sending} initial={line} /></>
      ) : filter === "package" ? (
        <><p className="m-0 text-meta text-fg-dim">{WORDS.packageHint}</p><PackageSource {...sending} initial={{ url: params.get("url") ?? "", sha256: params.get("sha256") ?? "" }} /></>
      ) : filter === "github" ? (
        <><p className="m-0 text-meta text-fg-dim">{WORDS.githubHint}</p>
          <GithubSource {...sending} initial={{ repo: params.get("repo") ?? "", tag: params.get("tag") ?? "", sha256: params.get("sha256") ?? "" }} /></>
      ) : filter === "registry" ? null : (
        <Loaded resource={checked} read="the checked list" skeleton={2} skeletonShape="row" isEmpty={() => false}>
          {(entries) => {
            const shown = entries.filter((e) => !needle || `${e.title} ${e.name} ${e.blurb ?? ""}`.toLowerCase().includes(needle));
            if (!entries.length) return <p className="m-0 text-meta text-fg-dim">Nothing is on the checked list yet.</p>;
            if (!shown.length) return address ? null : <p className="m-0 text-meta text-fg-dimmer">{WORDS.noChecked}</p>;
            /* THE DEFAULT CATALOG IS WHAT ANYONE CAN RUN. A plugin that needs a service on your own network is the homelab pack: one folded group, opened by a search that finds it. */
            const anywhere = shown.filter((e) => !inPack(e));
            const pack = shown.filter(inPack);
            const card = (e: Checked) => <CheckedCard key={e.name} entry={e} start={(source) => start(source)} starting={starting} by />;
            return (
              <>
                {anywhere.length ? <ul aria-label="the checked list" className={CARDS}>{anywhere.map(card)}</ul> : null}
                {pack.length ? (
                  <section aria-label={PACK.title} className="flex flex-col gap-1">
                    {/* Folded or open, the group says what it needs, so nobody adds one without knowing. */}
                    <Fold key={needle ? "found" : "folded"} defaultOpen={Boolean(needle) && !anywhere.length} testId="homelab-pack"
                      label={<span>{PACK.title} · {PACK.count(pack.length)}</span>} labelClassName="text-body font-semibold text-fg hover:text-fg-dim">
                      <ul aria-label={PACK.title} className={`${CARDS} mt-3`}>{pack.map(card)}</ul>
                    </Fold>
                    <p className="m-0 text-meta text-fg-dim">{PACK.line}</p>
                  </section>
                ) : null}
              </>
            );
          }}
        </Loaded>
      )}
      {/* One section in one place for All and for the registry's own filter, so switching between them keeps what it found. */}
      {registry ? <RegistryResults words={typed} start={(source) => start(source)} starting={starting} alone={filter === "registry"} /> : null}
      {typedForm ? <Said text={said} bad /> : null}
      {filter === null || filter === "checked" ? (
        <p className="m-0 text-meta text-fg-dimmer">
          <Icon name="info" size={12} className="mr-1 inline align-[-1px]" />{WORDS.more}{" "}
          <Link to={`${MARKET}?source=package`} className="text-brand">package</Link> {WORDS.orRepo}{" "}
          <Link to={`${MARKET}?source=github`} className="text-brand">GitHub repository</Link>.
        </p>
      ) : null}
    </>
  );
}

/** The Plugins door's second tab. */
export default function Marketplace() {
  const approvals = useRevision("approvals");
  const installed = useResource<Plugin[]>(() => api<Plugin[]>("/plugins"), [approvals]);
  return <PluginsHead count={installed.data?.length} tab="marketplace"><MarketplaceBody /></PluginsHead>;
}
