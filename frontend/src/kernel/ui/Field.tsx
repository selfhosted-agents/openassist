/* The form controls this vocabulary lacked: a text, select or textarea `Field` and an on/off
 * `Toggle`. Every field has a real `<label htmlFor>` and never a placeholder standing in for
 * one: a placeholder is gone the moment you type, which is exactly when you look up to check
 * what the box is. An error is wired to its control with `aria-describedby` and
 * `aria-invalid`; a red sentence under a box is otherwise only a sentence.
 *
 * THE SIX INTERACTION STATES
 *
 *   rest      the ordinary control: `bg-surface-2`, `border-line`
 *   hover     a surface step, `bg-surface-2` to `bg-surface-3`, never a border colour alone
 *   focus     the global 2px ring and nothing else. There is no focus class in this file and
 *             there must not be one: `index.css` draws the ring on every focusable element,
 *             and `outline-none` would only be a latent hole, since an unlayered rule beats
 *             the layered utility whatever its specificity.
 *   active    a pointer-down step, in the opposite direction from hover: a held control sinks
 *             to the ground its card sits on. The surface ladder is closed at three steps.
 *   busy      the value is being written. Drawn at a different opacity from disabled on
 *             purpose: "you may not touch this" and "I am dealing with what you did" are
 *             different sentences. `aria-busy` says the same to a listener.
 *   disabled  40% opacity and a reason. `disabledReason` renders as a visible sentence, not
 *             a tooltip; see `reasonShown`.
 *
 * Nothing here moves between those states, so there is no motion utility in this file and
 * there may not be: the motion budget is a named list of CSS classes, and a class attribute
 * in a component is not on it. The switch changes state instantly, its knob drawn at one of
 * two `left` offsets and never eased between them.
 *
 * Colour comes from token names only. A field error is `stop`; a disabled reason is `signal`,
 * because an inert control is waiting on some other lever. The switch is on in the brand colour and a field is white with a brand border, as the prototype draws them:
 * the brand is a role, not one of the four hues, so neither spends a meaning.
 */
import { useId } from "react";
import type { ComponentPropsWithoutRef, ReactNode } from "react";

/** Every state a control can be in, resolved in JavaScript rather than as `disabled:` and
 *  `aria-busy:` variants: two variants that both set `opacity` on one element are decided by
 *  the order Tailwind emits them in. Busy takes precedence over disabled, so an `if` says it
 *  once. */
function stateClasses(disabled: boolean, busy: boolean, pointer: string): string {
  if (busy) return "opacity-70 cursor-progress";
  if (disabled) return "opacity-40 cursor-not-allowed";
  /* Hover steps up the surface ladder and active sinks to `surface`, the card's own ground, so
     a held control recedes into its card. The border follows but never leads. */
  return `${pointer} hover:bg-surface-3 hover:border-line-hi
          active:bg-surface active:border-line-hi`;
}

/** The shell of a text control (`.input`, index.css), minus the state. `w-full`, not a width: the
 *  caller sizes the wrapper and the control fills it. The focused border is said again as a utility, or the hover one would win over it. */
const CONTROL = "input w-full focus-visible:border-brand";

type FieldOwn = {
  /** What this box is, as a person would say it. Required, and rendered as a real
   *  `<label htmlFor>`. */
  label: string;
  /** The label leaves the screen but stays in the accessibility tree. Only when a visible
   *  heading already names this control; never to make a form tidier. */
  labelHidden?: boolean;
  /** What to put in the box, or what the value means. Sits under the control, wired with
   *  `aria-describedby` so it is read out with the field. */
  hint?: string;
  /** What went wrong with what is in the box now. Announced (`role="alert"`), wired
   *  (`aria-describedby`) and flagged (`aria-invalid`). */
  error?: string | null;
  required?: boolean;
  disabled?: boolean;
  /** Why it cannot be used, in a sentence. Never disable silently. */
  disabledReason?: string;
  /** Whether that reason renders as a visible line under the control. Default true. A `title`
   *  reaches only a hovering mouse, and a disabled control is not in the tab order, so a
   *  tooltip on one is unreachable by keyboard by construction. The `title` is the extra, not
   *  the mechanism. Pass `false` only when the sentence is already on screen and belongs to
   *  more than this control. */
  reasonShown?: boolean;
  /** The value is being written right now. Drawn differently from disabled: 70% and a progress
   *  cursor, against 40% and a barred one. */
  busy?: boolean;
  /** Figures, ids, paths, times, commands. Plain prose stays in the sans. */
  mono?: boolean;
  /** Classes for the WRAPPER — width, flex behaviour, margins. The control fills it. */
  className?: string;
  id?: string;
};

/** One member of the union per tag: `as` discriminates, and every native prop the tag has
 *  comes with it, so `rows` is accepted on a textarea and refused on an input. */
type Of<Tag extends "input" | "textarea" | "select"> =
  FieldOwn & Omit<ComponentPropsWithoutRef<Tag>,
                  keyof FieldOwn | "aria-describedby" | "aria-invalid">;

export type FieldProps =
  | (Of<"input"> & { as?: "input" })
  | (Of<"textarea"> & { as: "textarea" })
  | (Of<"select"> & { as: "select"; children: ReactNode });

export function Field(props: FieldProps) {
  const {
    label, labelHidden, hint, error, required, disabled = false, disabledReason,
    reasonShown = true, busy = false, mono, className,
  } = props;

  /* `useId`, not a counter or the slugified label: the label is not unique, and a duplicate
     `id` makes `htmlFor` bind to whichever one the browser found first. */
  const auto = useId();
  const id = props.id ?? auto;
  const hintId = `${id}-hint`;
  const errorId = `${id}-error`;
  const reasonId = `${id}-reason`;

  /* Every sentence about this control, in reading order, as one `aria-describedby`: a listener
     hears them in the order given. */
  const reason = disabled && disabledReason ? disabledReason : undefined;
  /* `reasonShown` gates the reference, not only the paragraph: otherwise the id names a `<p>`
     that was never rendered, and an `aria-describedby` pointing at nothing describes nobody. */
  const described = [
    hint ? hintId : null,
    error ? errorId : null,
    reason && reasonShown ? reasonId : null,
  ].filter(Boolean).join(" ") || undefined;

  const wired = {
    id,
    disabled: disabled || busy,
    required,
    "aria-describedby": described,
    "aria-invalid": error ? true : undefined,
    "aria-busy": busy || undefined,
    /* The extra, never the mechanism — see `reasonShown`. */
    title: reason,
  } as const;

  const shell = `${CONTROL} ${mono ? "font-mono" : ""} ${error ? "border-stop" : ""}`;

  /* Split per tag, deliberately: object rest over a union produces a union of rests, which
     cannot be spread into one concrete element. Narrowing first gives each element exactly
     its own props with no cast. The underscore names are the destructure-to-omit idiom
     (eslint's `varsIgnorePattern`); they keep the field's own props off the DOM node. */
  let control: ReactNode;
  if (props.as === "textarea") {
    const { label: _l, labelHidden: _lh, hint: _h, error: _e, disabledReason: _dr,
            reasonShown: _rs, busy: _b, mono: _m, className: _c, as: _a,
            ...native } = props;
    control = <textarea {...native} {...wired}
      className={`${shell} resize-y ${stateClasses(disabled, busy, "cursor-text")}`} />;
  } else if (props.as === "select") {
    const { label: _l, labelHidden: _lh, hint: _h, error: _e, disabledReason: _dr,
            reasonShown: _rs, busy: _b, mono: _m, className: _c, as: _a,
            ...native } = props;
    control = <select {...native} {...wired}
      className={`${shell} max-nav:min-h-11 ${stateClasses(disabled, busy, "cursor-pointer")}`} />;
  } else {
    const { label: _l, labelHidden: _lh, hint: _h, error: _e, disabledReason: _dr,
            reasonShown: _rs, busy: _b, mono: _m, className: _c, as: _a,
            ...native } = props;
    control = <input {...native} {...wired}
      className={`${shell} ${stateClasses(disabled, busy, "cursor-text")}`} />;
  }

  return (
    <div className={`min-w-0 ${className ?? ""}`}>
      <label htmlFor={id}
        className={labelHidden
          ? "sr-only"
          : "block text-ui font-medium text-fg mb-1"}>
        {label}
        {/* `aria-hidden`: the asterisk is the sighted half of "required". A screen reader already
            announces the native `required` and would say it twice. */}
        {required ? <span aria-hidden="true" className="text-fg-dimmer"> *</span> : null}
      </label>
      {control}
      {hint ? <p id={hintId} className="mt-1 text-meta text-fg-dim">{hint}</p> : null}
      {/* `role="alert"`: an error that appears after a failed save appears without focus moving,
          so a listener hears nothing unless the region announces itself. */}
      {error ? (
        <p id={errorId} role="alert" className="mt-1 text-meta text-stop">{error}</p>
      ) : null}
      {/* `role="note"` rather than an alert: nothing is wrong, this control is simply not the one
          deciding today. */}
      {reason && reasonShown ? (
        <p id={reasonId} role="note" className="mt-1 text-meta text-signal">{reason}</p>
      ) : null}
    </div>
  );
}

/** The one on/off control, as `role="switch"` with `aria-checked`: announced as on or off.
 *
 *  A button, not an input, with the label inside it. That makes the visible words the
 *  accessible name, makes clicking the words work, and puts the focus ring around the whole
 *  control rather than around a small box beside it. It is the argument `Fold` makes for not
 *  using `<details>`: the native element does not expose the role the thing has.
 *
 *  Never a lone icon: `label` is required and renders on screen, and `labelHidden` exists for
 *  the case where a visible heading already names it.
 *
 *  It changes state instantly. There is no motion on the knob, by rule: the motion budget is
 *  a named list of CSS classes and a class attribute in a component is not on it. */
export function Toggle({ label, ariaLabel, labelHidden, labelClassName, className,
                         align = "center", checked, onChange, disabled = false,
                         disabledReason, reasonShown = true, busy = false, title,
                         testId }: {
  label: string;
  /** When the visible word is terse ("on", "compile"), the name a listener needs. Same prop,
   *  same reason, as `Fold`'s. */
  ariaLabel?: string;
  labelHidden?: boolean;
  /** Overrides the quiet house style on the visible words. */
  labelClassName?: string;
  /** Classes for the wrapper — flex behaviour and width, so a switch can be the growing
   *  item in a row. */
  className?: string;
  /** Where the track sits against a label that wraps. `center` for one-word switches; `start`
   *  for a switch whose label is a sentence, so the control sits on the first line.
   *
   *  A prop rather than a class the caller passes: `items-start` in `className` would be a
   *  second `align-items` utility on the wrapper beside its own `items-center`, and two
   *  same-specificity utilities are decided by the order Tailwind emitted them in. Resolved
   *  here, in one place, the way `stateClasses` resolves opacity. */
  align?: "center" | "start";
  checked: boolean;
  /** The next value, not an event: a caller that has to reach into `event.target.checked` can
   *  read the wrong element by mistake. */
  onChange: (next: boolean) => void;
  disabled?: boolean;
  disabledReason?: string;
  reasonShown?: boolean;
  /** The write is in flight. The switch refuses a second press until the answer lands. */
  busy?: boolean;
  /** As `Button`'s `title`: the sentence for a switch whose consequence is not obvious from its
   *  label. An addition to the label, not a substitute. */
  title?: string;
  testId?: string;
}) {
  const auto = useId();
  const reasonId = `${auto}-reason`;
  const inert = disabled || busy;
  /* Gated on `reasonShown` as in `Field`: a describedby naming an element that was not
     rendered describes nobody. */
  const reason = disabled && disabledReason ? disabledReason : undefined;

  return (
    <span className={`inline-flex items-center gap-2 ${className ?? ""}`}>
      <button type="button" role="switch" aria-checked={checked}
        aria-label={ariaLabel} aria-busy={busy || undefined}
        aria-describedby={reason && reasonShown ? reasonId : undefined}
        title={reason ?? title}
        disabled={inert}
        data-testid={testId}
        onClick={() => onChange(!checked)}
        /* `-mx-1 -my-0.5` takes back the padding that gives the hover surface room, so the switch
           occupies exactly the space it would without one. */
        className={`inline-flex gap-2 rounded-sm border border-transparent
                    ${align === "start" ? "items-start" : "items-center"}
                    bg-transparent px-1 py-0.5 -mx-1 -my-0.5 max-nav:-my-2 max-nav:min-h-11 text-ui text-fg-dim
                    ${busy ? "opacity-70 cursor-progress"
                           : disabled ? "opacity-40 cursor-not-allowed"
                                      : `cursor-pointer hover:text-fg hover:bg-surface-2
                                         active:bg-surface-3`}`}>
        <span aria-hidden="true"
          className={`relative inline-flex h-[1.625rem] w-[2.625rem] shrink-0 rounded-pill border
                      ${align === "start" ? "mt-px" : ""}
                      ${checked ? "border-brand bg-brand" : "border-line-ctl bg-surface-3"}`}>
          {/* `left`, not a transform, at one of two offsets and never between them: the knob is 20px in a track of 42, so it rests 2px from the end it is
              at. It is the brand's ink on a brand track and the surface on a grey one, so it reads in both themes. */}
          <span className={`absolute top-[0.125rem] size-5 rounded-pill [box-shadow:var(--shadow-1)]
                            ${checked ? "left-[1.125rem] bg-brand-ink" : "left-[0.125rem] bg-surface"}`} />
        </span>
        <span className={labelHidden ? "sr-only" : (labelClassName ?? "min-w-0 text-left")}>
          {label}
        </span>
      </button>
      {reason && reasonShown ? (
        <span id={reasonId} role="note" className="text-meta text-signal">{reason}</span>
      ) : null}
    </span>
  );
}
