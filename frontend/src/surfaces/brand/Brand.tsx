/* `/brand`: the mark, its states and the five safety colours (`docs/specs/6-interface.md`). The mark is the Window and there is nothing to choose between: the page is static, nothing on
 * it is read or written, and it is a page of Settings (Appearance leads here). */
import { Brand as Wordmark } from "../../kernel/shell/Brand";
import { Mark, type MarkState } from "../../kernel/ui/Mark";
import { Page } from "../../kernel/ui/kit";

const STATES: { state: MarkState; name: string; says: string }[] = [
  { state: "rest", name: "At rest", says: "Nothing is going on." },
  { state: "heard", name: "Heard you", says: "The pane pops once and stays a size larger: your message arrived." },
  { state: "thinking", name: "Thinking", says: "The lit pane walks the four panes while a chat reads or answers." },
  { state: "working", name: "Working", says: "The pane steps one quarter for each tool call and rests in the upper right." },
  { state: "waiting", name: "Waiting on you", says: "The pane turns amber: a card needs your answer." },
  { state: "done", name: "Done", says: "The pane blinks once and the frame turns brand blue." },
  { state: "noted", name: "Noted", says: "An outline square in the upper left pane: something was kept in memory." },
  { state: "stopped", name: "Refused or stopped", says: "A filled red square with a bar: it cannot be misread as a pane." },
  { state: "offline", name: "Offline", says: "A dashed frame and a grey pane: this page cannot reach your OpenAssist." },
];

/** The five colours and the one thing each means, and nothing else. */
const COLOURS: { name: string; swatch: string; says: string }[] = [
  { name: "Blue", swatch: "var(--brand)", says: "An action, work that is running, or work that is done." },
  { name: "Green", swatch: "var(--here)", says: "Stayed on your machine." },
  { name: "Amber", swatch: "var(--signal-solid)", says: "Waiting on you." },
  { name: "Red", swatch: "var(--stop)", says: "Refused, failed or stopped." },
  { name: "Grey", swatch: "var(--sent)", says: "Left your network." },
];

export default function BrandPage() {
  return (
    <Page title="Brand" subtitle="One lit window: a light on at home.">
      <div className="flex flex-col gap-8">
        <section aria-labelledby="brand-mark" className="flex flex-col gap-2.5">
          <h2 id="brand-mark" className="m-0 text-title font-semibold text-fg">The mark</h2>
          <div className="card flex flex-wrap items-center gap-7 p-4">
            <Wordmark plain />
            <div className="flex items-end gap-4 text-fg">{[16, 24, 32, 64].map((s) => <Mark key={s} size={s} />)}</div>
            <p className="m-0 max-w-[26rem] text-body text-fg-dim">Two shapes and no diagonals, so it stays crisp at 16 px. The name is set in the system font.</p>
          </div>
        </section>
        <section aria-labelledby="brand-states" className="flex flex-col gap-2.5">
          <h2 id="brand-states" className="m-0 text-title font-semibold text-fg">Its nine states</h2>
          <ul aria-label="the nine states" className="m-0 grid list-none grid-cols-1 gap-3 p-0 min-[40rem]:grid-cols-3">
            {STATES.map((s) => (
              <li key={s.state} className="card flex flex-col items-start gap-2 p-4">
                <Mark size={32} state={s.state} />
                <b className="text-ui text-fg">{s.name}</b>
                <p className="m-0 text-body text-fg-dim">{s.says}</p>
              </li>
            ))}
          </ul>
        </section>
        <section aria-labelledby="brand-colours" className="flex flex-col gap-2.5">
          <h2 id="brand-colours" className="m-0 text-title font-semibold text-fg">The five safety colours</h2>
          <ul aria-label="the five colours" className="m-0 grid list-none grid-cols-1 gap-3 p-0 min-[40rem]:grid-cols-5">
            {COLOURS.map((c) => (
              <li key={c.name} className="card flex flex-col gap-2 p-4">
                <span aria-hidden="true" className="block h-8 rounded-in" style={{ background: c.swatch }} />
                <b className="text-ui text-fg">{c.name}</b>
                <p className="m-0 text-body text-fg-dim">{c.says}</p>
              </li>
            ))}
          </ul>
        </section>
      </div>
    </Page>
  );
}
