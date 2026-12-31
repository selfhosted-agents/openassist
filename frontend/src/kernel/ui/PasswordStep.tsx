/* THE PASSWORD ON A HIGH-STAKES CARD: a card the server lists in `password_for` asks for the account password, inline, before its allow
 * is posted. The server is the control (`core/api/v1/account.require_presence`); this is only where the owner types it.
 *
 * Nothing here is kept: the field is cleared after every post, and no proof is remembered, so the next such card asks again. A wrong password
 * keeps the card waiting, with the server's sentence. The field is a form of its own, so Enter submits it, and a letter typed in it is never one
 * of the card's keys (the card ignores keys from a field). */
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import { useAccountName } from "../lib/accountName";
import type { Approval } from "../lib/approvaltypes";
import { Shown } from "./Shown";

/** What the card says above the field. */
export const PASSWORD_ASKS = "Type your password to allow this, so a copied sign-in alone cannot do it.";

/** Does an allow with this scope ask for the password? `each` (the unscoped approve of a card that starts something) is `once`. */
export function asksPassword(row: Pick<Approval, "password_for">, scope: string): boolean {
  return scope !== "deny" && ((row.password_for ?? []) as readonly string[]).includes(scope === "each" ? "once" : scope);
}

export { PRESENCE_CODES } from "../lib/presence";

export function PasswordStep({ verbLabel, busy, error, onSubmit, onCancel, act, quiet }: {
  /** The verb the password allows, as its button says it ("Allow once"). */
  verbLabel: string;
  /** What it allows, the act and its object, in the server's words (`presenceacts`): drawn as text over the field. */
  act?: string | null;
  /** The field's sentence is already drawn above it (the sheet's description): its label is then the one word, so no reader meets the sentence twice. */
  quiet?: boolean;
  busy: boolean;
  /** The server's sentence for the last try, if it failed. */
  error?: string | null;
  onSubmit: (password: string) => void;
  onCancel: () => void;
}) {
  const [password, setPassword] = useState("");
  const username = useAccountName();
  const field = useRef<HTMLInputElement | null>(null);
  useEffect(() => { field.current?.focus(); }, []);
  /* A FAILED TRY CLEARS THE FIELD and puts the cursor back in it. */
  useEffect(() => { if (error) { setPassword(""); field.current?.focus(); } }, [error]);

  function submit(e: FormEvent) {
    e.preventDefault();
    e.stopPropagation();
    if (!password || busy) return;
    const typed = password;
    setPassword("");
    onSubmit(typed);
  }
  function onKey(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Escape") { e.stopPropagation(); onCancel(); }
  }
  return (
    <form data-testid="approval-password" onSubmit={submit} className="m-0 mt-2 flex flex-col gap-1.5">
      {act ? <p data-testid="approval-password-act" className="m-0 text-ui font-semibold text-fg [overflow-wrap:anywhere]"><Shown text={act} /></p> : null}
      {/* THE ACCOUNT THIS PASSWORD IS FOR, hidden, so a password manager offers the credential the sign-in page fills and not another saved one. */}
      {username ? <input type="text" name="username" autoComplete="username" value={username} readOnly hidden data-testid="approval-password-username" /> : null}
      <label htmlFor="approval-password-field" className={quiet ? "sr-only" : "text-meta text-fg"}>{quiet ? "Password" : PASSWORD_ASKS}</label>
      <div className="flex flex-wrap items-center gap-2">
        <input id="approval-password-field" ref={field} type="password" name="password" autoComplete="current-password" value={password}
          onChange={(e) => setPassword(e.target.value)} onKeyDown={onKey} disabled={busy} aria-invalid={error ? true : undefined}
          aria-describedby={error ? "approval-password-error" : undefined}
          className="h-8 min-w-0 flex-1 rounded-sm border border-line-hi bg-surface px-2 font-sans text-ui text-fg max-nav:h-11" />
        <button type="submit" disabled={busy || !password} aria-busy={busy || undefined}
          className="inline-flex h-8 cursor-pointer items-center rounded-sm border border-brand bg-brand px-2.5 text-ui font-semibold text-brand-ink hover:enabled:border-brand-2 hover:enabled:bg-brand-2 disabled:cursor-default disabled:opacity-40 max-nav:h-11">
          {verbLabel}
        </button>
        <button type="button" onClick={onCancel} disabled={busy}
          className="inline-flex h-8 cursor-pointer items-center rounded-sm border-0 bg-transparent px-2 text-meta text-fg-dim hover:enabled:text-fg disabled:opacity-40 max-nav:h-11">
          Cancel
        </button>
      </div>
      {error ? <p id="approval-password-error" role="alert" data-testid="approval-password-error" className="m-0 text-meta text-stop"><Shown text={error} /></p> : null}
    </form>
  );
}
