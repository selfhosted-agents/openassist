/* What a thing touches, as cells you can scan: a label over a value (Reads, Writes, Sends, Model). The colours keep their two meanings: green for what stays on this machine,
 * purple for what leaves it, and only on a value whose words already say so. Four across; two on a phone. */

export type Touch = { label: string; value: string; tone?: "here" | "sent" };

const TONE = { here: { text: "text-here", dot: "bg-here" }, sent: { text: "text-sent", dot: "bg-sent" } } as const;

export function Touches({ items, label }: { items: Touch[]; label: string }) {
  return (
    <ul aria-label={label} className="m-0 grid list-none grid-cols-4 gap-2 p-0 max-nav:grid-cols-2">
      {items.map((item) => (
        <li key={item.label} className="min-w-0 rounded-m bg-surface px-3 py-2.5 shadow-rest">
          <div className="text-eyebrow font-semibold uppercase text-fg-dimmer">{item.label}</div>
          <div className={`mt-0.5 flex items-start gap-1.5 text-meta font-semibold leading-snug [overflow-wrap:anywhere] ${item.tone ? TONE[item.tone].text : "font-medium text-fg-dim"}`}>
            {item.tone ? <span aria-hidden="true" className={`mt-1.5 size-[7px] shrink-0 rounded-full ${TONE[item.tone].dot}`} /> : null}
            {item.value}
          </div>
        </li>
      ))}
    </ul>
  );
}
