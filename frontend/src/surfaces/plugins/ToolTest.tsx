/* A plugin's Test: run one of its reads set to Allow, with arguments the owner types, and see what it returned, with no model in the way
 * (`POST /plugins/{name}/tools/{tool}/test`, `docs/specs/plugins.md`, "Test"). Only a tool the server marks `testable` is offered: a write,
 * a send, a destructive read and a tool at Ask or Off have no Test here, and the server refuses them whatever this page sends.
 *
 * THE FORM'S WORDS ARE THE PRODUCT'S. An argument's name is the plugin author's text, so it is drawn only when the server found it an identifier
 * (`form: "fields"`): as plain words (`plainName`: "Per page") with the identifier itself beside it in monospace; any other schema is one JSON box
 * with no label of the plugin's. A fixed sentence over the form says that what is typed goes to the plugin. The tool picked first is a read that
 * needs nothing typed, so a first Test works as it stands.
 *
 * WHAT COMES BACK IS NOT THE PRODUCT'S. The tool's answer and every reason the read path gave (`says`) are drawn in a box that says so, as plain
 * text (a text node: never markdown, never HTML, so a link in it is words and not a link), with every character that acts written out (`Shown`)
 * after the card's lookalike rules (`visibleText`); the server has already done both and cut it. An answer that is a list or an object comes with
 * its outline (a count, the first rows, the plain fields), drawn in the same marked box, and the raw text one fold below. The product's own
 * outcome sentence stands outside the box. Nothing here is sent anywhere, and leaving the page drops it. */
import { useId, useState } from "react";

import { api } from "../../kernel/lib/api";
import { visibleText } from "../../kernel/lib/lookalike";
import { Button, Fold } from "../../kernel/ui/kit";
import { Field } from "../../kernel/ui/Field";
import { Said, errorText } from "../../kernel/ui/feedback";
import { Shown } from "../../kernel/ui/Shown";
import { toolTitle } from "./words";
import type { Outline, Outside, PluginDetail, Tested, TestInput, Tool } from "./types";

/** How long the page waits: a test may start the plugin's room (up to three minutes) and call it (up to two), as a model's first call does. */
const PATIENCE_MS = 340_000;

export const TEST_WORDS = {
  none: "No tool here can be tested. Only a read set to Allow can be tried here; a tool that asks first is tried in a chat, where you approve the call.",
  warn: "What you type here is sent to the connector. Never type a password or a key.",
  json: "Arguments, as one JSON object",
  jsonWhy: "This tool's argument names are not all plain identifiers, so they are not drawn as fields.",
  returned: "What the tool returned",
  raw: "Raw answer",
  error: "What the connector said",
  reason: "The reason given",
  outside: "Text from the connector or the path it ran on, not from OpenAssist. It is shown as plain text; links in it do not open.",
} as const;

function size(bytes: number): string {
  return bytes < 1024 ? `${bytes} byte${bytes === 1 ? "" : "s"}` : `${(bytes / 1024).toFixed(1)} KB`;
}

const seconds = (ms: number) => `${(ms / 1000).toFixed(1)} s`;

/** The outcome in one sentence, in the product's words: the tool's own words are never in it. */
export function outcomeLine(tested: Tested): string {
  switch (tested.outcome) {
    case "worked":
      return `Worked in ${seconds(tested.elapsed_ms)}: ${size(tested.result?.bytes ?? 0)} returned.`
        + (tested.result?.truncated ? ` Showing the first ${tested.limit.toLocaleString("en-US")} characters.` : "");
    case "refused":
      return "Refused by policy. Nothing was run.";
    case "timed_out":
      return `Timed out after ${seconds(tested.elapsed_ms)}.`;
    default:
      return `The connector failed after ${seconds(tested.elapsed_ms)}.`;
  }
}

/** Outside text in its marked box. */
function OutsideBox({ title, text }: { title: string; text: Outside }) {
  return (
    <div data-testid="tool-test-outside" className="rounded-in border border-line bg-surface-2">
      <div className="border-b border-line px-3 py-1.5">
        <b className="text-meta font-semibold text-fg">{title}</b>
        <p className="m-0 text-micro text-fg-dimmer">{TEST_WORDS.outside}</p>
        {text.lookalike ? <p className="m-0 text-micro text-signal">Some letters look like others and are spelled out.</p> : null}
      </div>
      <pre data-testid="tool-test-text" className="m-0 max-h-[24rem] overflow-auto whitespace-pre-wrap px-3 py-2 font-mono text-meta text-fg [overflow-wrap:anywhere]">
        <Shown text={visibleText(text.text)[0]} lines />
      </pre>
    </div>
  );
}

/** A list's count and first rows, or an object's fields, above the raw answer: still outside text, so in the same marked box, every value written out. */
function OutlineBox({ outline }: { outline: Outline }) {
  const said = (text: string) => <Shown text={visibleText(text)[0]} />;
  const rows = outline.rows ?? [];
  return (
    <div data-testid="tool-test-outline" className="rounded-in border border-line bg-surface-2">
      <div className="border-b border-line px-3 py-1.5">
        <b className="text-meta font-semibold text-fg">{TEST_WORDS.returned}</b>
        <p className="m-0 text-micro text-fg-dimmer">{TEST_WORDS.outside}</p>
      </div>
      <div className="flex flex-col gap-1.5 px-3 py-2 text-meta text-fg [overflow-wrap:anywhere]">
        {outline.count !== undefined ? (
          <p className="m-0 font-medium">{`${outline.count} item${outline.count === 1 ? "" : "s"}${outline.count > rows.length ? `, the first ${rows.length} shown` : ""}`}</p>
        ) : null}
        {rows.length ? (
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {rows.map((row, i) => (
              <li key={i}>{row.map(([name, value], j) => (
                <span key={j}>{j ? <span className="text-fg-dimmer"> · </span> : null}{name ? <span className="text-fg-dim">{said(name ?? "")}: </span> : null}{said(value ?? "")}</span>
              ))}</li>
            ))}
          </ul>
        ) : null}
        {outline.fields?.length ? (
          <dl className="m-0 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-3 gap-y-0.5">
            {outline.fields.map(([name, value], i) => (
              <div key={i} className="contents"><dt className="text-fg-dim">{said(name ?? "")}</dt><dd className="m-0">{said(value ?? "")}</dd></div>
            ))}
          </dl>
        ) : null}
        {outline.more ? <p className="m-0 text-fg-dimmer">{`and ${outline.more} more field${outline.more === 1 ? "" : "s"} in the raw answer`}</p> : null}
      </div>
    </div>
  );
}

type Typed = Record<string, string>;
/** The key the single JSON box is typed under. */
const WHOLE = "\u0000json";

/** A field's name in plain words, from the identifier the server sent (never a sentence of the plugin's): `perPage` is "Per page", `owner` "Owner". The
 *  identifier itself stays beside it in monospace. */
export const plainName = (name: string): string => {
  const words = name.replace(/([a-z0-9])([A-Z])/g, "$1 $2").replace(/[_.-]+/g, " ").trim().toLowerCase();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : name;
};
const named = plainName;

/** The typed form as the arguments the tool takes, or the sentence for the first field that is not one. An empty optional field is left out. */
export function argsOf(inputs: TestInput[] | null, typed: Typed): Record<string, unknown> | string {
  if (inputs === null) {
    const raw = (typed[WHOLE] ?? "").trim() || "{}";
    try {
      const value: unknown = JSON.parse(raw);
      return value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : "The arguments are one JSON object.";
    } catch {
      return "The arguments are not JSON.";
    }
  }
  const out: Record<string, unknown> = {};
  for (const field of inputs) {
    const raw = typed[field.name] ?? "";
    if (raw.trim() === "") {
      if (field.required) return `${named(field.name)} is required.`;
      continue;
    }
    if (field.kind === "string") out[field.name] = raw;
    else if (field.kind === "boolean") out[field.name] = raw === "true";
    else if (field.kind === "number" || field.kind === "integer") {
      const value = Number(raw);
      if (!Number.isFinite(value) || (field.kind === "integer" && !Number.isInteger(value))) return `${named(field.name)} is a${field.kind === "integer" ? "n integer" : " number"}.`;
      out[field.name] = value;
    } else {
      try {
        out[field.name] = JSON.parse(raw);
      } catch {
        return `${named(field.name)} is not JSON.`;
      }
    }
  }
  return out;
}

const CONTROL = "w-full rounded-in border border-line-ctl bg-surface px-3 py-2 font-mono text-ui text-fg focus-visible:border-brand";

/** One argument: its label is the identifier in plain words (`plainName`), the identifier itself only on hover, never a sentence of the plugin's. */
function InputField({ field, value, set }: { field: TestInput; value: string; set: (to: string) => void }) {
  const id = useId();
  const options = field.kind === "boolean" ? ["true", "false"] : field.choices?.map(String);
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} data-testid="tool-test-arg" title={field.name} className="text-meta text-fg">
        {plainName(field.name)}{field.required ? "" : " (optional)"}{field.kind === "json" ? " · JSON" : ""}
      </label>
      {options ? (
        <select id={id} className={CONTROL} value={value} onChange={(e) => set(e.target.value)}>
          <option value="">{field.required ? "Choose" : "Not set"}</option>
          {options.map((option) => <option key={option} value={option}>{visibleText(option)[0]}</option>)}
        </select>
      ) : field.kind === "json" ? (
        <textarea id={id} rows={3} className={CONTROL} value={value} onChange={(e) => set(e.target.value)} />
      ) : (
        <input id={id} className={CONTROL} inputMode={field.kind === "string" ? undefined : "decimal"} value={value} onChange={(e) => set(e.target.value)} />
      )}
    </div>
  );
}

function WholeBox({ value, set }: { value: string; set: (to: string) => void }) {
  const id = useId();
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-meta text-fg-dim">{TEST_WORDS.json}</label>
      <textarea id={id} rows={4} className={CONTROL} placeholder="{}" value={value} onChange={(e) => set(e.target.value)} />
      <p className="m-0 text-micro text-fg-dimmer">{TEST_WORDS.jsonWhy}</p>
    </div>
  );
}

/** A tool a first Test of runs as it is: a form whose fields are all optional, so pressing Test with nothing typed works. */
const readyToRun = (tool: Tool) => tool.form === "fields" && !(tool.inputs ?? []).some((field) => field.required);

/** `onTested` reads the plugin again once a Test answered: a 401 marks its key rejected and an answer clears that (`key_refused`), and the page says so at once. */
export function ToolTest({ plugin, onTested }: { plugin: PluginDetail; onTested?: () => void }) {
  const tools = plugin.tools.filter((tool): tool is Tool & { testable: true } => tool.testable === true);
  /* THE FIRST TEST WORKS AS IT STANDS: the tool picked to start is a read that needs nothing typed ("Get me", not "Get commit" and its three fields). */
  const [picked, setPicked] = useState((tools.find(readyToRun) ?? tools[0])?.name ?? "");
  const [typed, setTyped] = useState<Typed>({});
  const [busy, setBusy] = useState(false);
  const [tested, setTested] = useState<Tested | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  if (!plugin.tools.length || plugin.state === "off") return null;
  const tool = tools.find((t) => t.name === picked) ?? tools[0];
  /* Fields only when the server drew them; anything else is the one JSON box. */
  const inputs = tool?.form === "fields" ? tool.inputs ?? [] : null;

  const run = () => {
    if (!tool || busy) return;
    const args = argsOf(inputs, typed);
    setTested(null);
    if (typeof args === "string") return setSaid(args);
    setSaid(null);
    setBusy(true);
    api<Tested>(`/plugins/${encodeURIComponent(plugin.name)}/tools/${encodeURIComponent(tool.name)}/test`,
      { method: "POST", body: { args }, patienceMs: PATIENCE_MS })
      .then((done) => { setTested(done); onTested?.(); })
      .catch((e: unknown) => setSaid(`Not run: ${errorText(e)}`))
      .finally(() => setBusy(false));
  };

  return (
    <section aria-label="Test a tool" className="card card-pad flex flex-col gap-3">
      <h2 className="m-0 text-title font-semibold">Test a tool</h2>
      {tool ? (
        <>
          <p className="m-0 text-body text-fg-dim">Runs one read once, the way the assistant would, without a model. Nothing is kept but a line saying you tested it.</p>
          <Field as="select" label="Tool" mono value={tool.name}
            onChange={(e) => { setPicked(e.target.value); setTyped({}); setTested(null); setSaid(null); }}>
            {tools.map((t) => <option key={t.name} value={t.name}>{visibleText(toolTitle(t.name))[0]}</option>)}
          </Field>
          <p data-testid="tool-test-warn" className="m-0 text-meta font-medium text-signal">{TEST_WORDS.warn}</p>
          {inputs === null
            ? <WholeBox value={typed[WHOLE] ?? ""} set={(to) => setTyped({ [WHOLE]: to })} />
            : inputs.map((field) => (
              <InputField key={field.name} field={field} value={typed[field.name] ?? ""} set={(to) => setTyped({ ...typed, [field.name]: to })} />
            ))}
          <div>
            <Button busy={busy} busyLabel="Running…" label={`Test ${tool.name}`} onClick={run}>Test</Button>
          </div>
          <Said text={said} bad />
          {tested ? (
            <div className="flex flex-col gap-2" role="status">
              <p data-testid="tool-test-outcome" className={`m-0 text-body ${tested.outcome === "worked" ? "text-fg" : "text-stop"}`}>{outcomeLine(tested)}</p>
              {tested.outcome === "worked" && tested.result && tested.outline ? (<>
                <OutlineBox outline={tested.outline} />
                <Fold label={TEST_WORDS.raw} testId="tool-test-raw"><div className="mt-2"><OutsideBox title={TEST_WORDS.returned} text={tested.result} /></div></Fold>
              </>) : tested.outcome === "worked" && tested.result ? <OutsideBox title={TEST_WORDS.returned} text={tested.result} /> : null}
              {tested.outcome !== "worked" && tested.says ? (
                <OutsideBox title={tested.outcome === "failed" ? TEST_WORDS.error : TEST_WORDS.reason} text={tested.says} />
              ) : null}
            </div>
          ) : null}
        </>
      ) : <p data-testid="tool-test-none" className="m-0 text-meta text-fg-dim">{TEST_WORDS.none}</p>}
    </section>
  );
}
