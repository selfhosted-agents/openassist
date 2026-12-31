/* The last line of defence for a render throw. Without it a throw in any view blanks the
 * entire app: white page, no message, and the only trace in a browser console nobody is
 * watching. Nothing on the server knows it happened, because every surface built to report
 * failures reads the server's own records, and a throw in the browser leaves none. `report()`
 * below is what closes that gap.
 *
 * Two jobs, separable on purpose. Keeping the app usable is this component's; telling the
 * server is `report()`'s, a plain function so the global handlers installed by `main.tsx` can
 * also call it for the errors React never sees: an unhandled promise rejection, a listener
 * that throws.
 *
 * IT CLAIMS ONLY WHAT IS TRUE. "This is the browser, not the server" and "already reported" are said once a report reached the server; one that did not says so. A chunk
 * that could not be fetched is the server being out of reach, not a render fault: it says that in place of the part that did not open (`offline` where the caller has a
 * place for it, else the part's whole box), and `onChunkFailed` lets the caller ask again next time, since React keeps a rejected `lazy()` rejected for good.
 */
import { Component, type ErrorInfo, type ReactNode } from "react";

import { report } from "../lib/clientError";
import { BROWSER_NOT_SERVER, isChunkLoadError, NOT_REPORTED, OPENS_WHEN_BACK, RELOAD } from "../lib/offline";

type Props = { children: ReactNode; where?: string; offline?: ReactNode; onChunkFailed?: () => void };
/** `reported`: null while the report is on its way, then whether it reached the server. */
type State = { error: Error | null; reported: boolean | null };

export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null, reported: null };
  private mounted = true;

  static getDerivedStateFromError(error: Error): Partial<State> {
    return { error, reported: null };
  }

  componentWillUnmount(): void {
    this.mounted = false;
  }

  /** A boundary with an `offline` place is for the chunk failure alone: any other error goes up to the boundary above, which says it. */
  private mine(error: Error): boolean {
    return this.props.offline === undefined || isChunkLoadError(error);
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    if (!this.mine(error)) return;
    if (isChunkLoadError(error)) this.props.onChunkFailed?.();
    void report({
      kind: "render",
      message: error.message,
      stack: error.stack || "",
      where: this.props.where || "app",
      componentStack: info.componentStack || "",
    }).then((reached) => { if (this.mounted) this.setState({ reported: reached }); });
  }

  render(): ReactNode {
    const { error, reported } = this.state;
    if (!error) return this.props.children;
    if (!this.mine(error)) throw error;

    if (isChunkLoadError(error)) {
      return this.props.offline ?? (
        <div role="alert" className="p-6 max-w-2xl">
          <p className="mt-0">{OPENS_WHEN_BACK}</p>
          <button type="button" className="mt-2 underline" onClick={() => { window.location.reload(); }}>{RELOAD}</button>
        </div>
      );
    }

    /* Deliberately not a generic apology. Error copy says what went wrong and what to do, and
       the most useful thing it can say is whether anyone knows: said once the report has
       reached the server, and said otherwise when it did not, because otherwise the reasonable
       assumption is that nobody knows. Reload is offered rather than performed: a boundary
       that reloads itself can loop on a deterministic render error. */
    return (
      <div className="p-6 max-w-2xl">
        <h2 className="text-lg font-semibold mt-0">This screen stopped rendering</h2>
        {reported === true ? <p>{BROWSER_NOT_SERVER}</p> : null}
        {reported === true ? (
          <p className="text-sm opacity-80">
            Already reported — it is recorded in the server's <code>client_errors</code> table.
          </p>
        ) : null}
        {reported === false ? <p>{NOT_REPORTED}</p> : null}
        {/* Token classes only: `index.css` switches Tailwind's default palette off
            (`--color-*: initial`), so a default-palette class here compiles to nothing and the
            block holding the error text would be transparent. The app picks its theme with
            `data-theme` on <html>, not `prefers-color-scheme`, so a `dark:` variant would not
            follow it either. */}
        <pre className="text-xs overflow-x-auto p-3 rounded-sm bg-surface-2 border border-line">
          {error.message}
        </pre>
        <button type="button" className="mt-2 underline"
          onClick={() => { window.location.reload(); }}>
          {RELOAD}
        </button>
      </div>
    );
  }
}
