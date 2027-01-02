/* The draft card: a mail tool's held call is drawn as the email, with Edit going through the amendment the decide route
 * already takes, and the decision staying in the thread as a decided card. The fixtures are a real row's shape: the preview's `action`
 * is the gateway's `digest.ActionLeading` rendering of the arguments in `preview.arguments`. What is held to here is that the card
 * shows exactly what a tap sends, and that no key decides behind an open editor or a dialog. */

import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi, beforeEach } from "vitest";
import { ApiError } from "../src/kernel/lib/api";
import { ApprovalCard } from "../src/kernel/shell/ApprovalCard";
import { DecisionRecords, forgetHistory } from "../src/kernel/shell/decisionRecords";
import { mailKind, mailOf, MOVED_HOLD_MS, amendedWith } from "../src/kernel/shell/mailfields";
import { PASSWORD_ASKS } from "../src/kernel/ui/PasswordStep";
import { OffNote, offTools, shellMissedFolders, WHOLE_DISK } from "../src/surfaces/chat/OffNote";
import { dropHolds, HOLD_MS, isHeld, setHoldMs, undoHold } from "../src/kernel/lib/decidehold";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

afterEach(() => { cleanup(); mocks.api.mockReset(); });

const TOOL = "mcp__google-workspace__draft_gmail_message";
const BODY = "Hey Marco,\n\nCount me in for Saturday.\n\nAlex";
const ARGS = { to: "marco@example.com", subject: "Re: Saturday meetup", body: BODY, cc: "dana@example.com" };

/** The gateway's card for these arguments (`ActionLeading` with `card_requires: ["to"]`): the lead, the send-shaped line, then the rest. */
function actionOf(args: Record<string, unknown>): string {
  const text = (v: unknown) => (Array.isArray(v) ? v.join(", ") : String(v ?? ""));
  return `to: ${text(args.to)}\nto ${text(args.to)} — ${text(args.subject)}: ${text(args.body)}\ncc: ${text(args.cc)}`;
}

let ids = 100;
function mail(over: Record<string, unknown> = {}, args: Record<string, unknown> = ARGS) {
  const id = ids++;
  return {
    id, trace_id: `t-mail-${id}`, span_id: `call-${id}`, ns: "memory", tool: TOOL, rule: "plugin-ask", reason: "send-direction tools ask first",
    requested_at: Date.now(), input_digest: "to marco@example.com", plugin: "google-workspace", kind: "plugin_tool",
    scopes: ["once", "run", "always"], preview: { kind: "tool_call", tool: TOOL, action: actionOf(args), arguments: JSON.stringify(args) },
    risk: "leaves-box", actionable: true, decided_at: null, decision: null, content_sha256: "a".repeat(64), preview_verified: true, ...over,
  } as never;
}

const names = () => screen.getAllByRole("button").filter((b) => b.textContent !== "▸Details").map((b) => b.textContent);
const card = (row: never) => render(<MemoryRouter><ApprovalCard row={row} /></MemoryRouter>);

describe("which calls are an email, and what they are drawn from", () => {
  it("knows the two mail tools by their wire name, and nothing that merely ends alike", () => {
    expect(mailKind(TOOL)).toBe("draft");
    expect(mailKind("mcp__google-workspace__send_gmail_message")).toBe("send");
    expect(mailKind("send_gmail_message")).toBeNull();
    expect(mailKind("mcp__x__constructor")).toBeNull();
    expect(mailKind("mcp__x__delete_gmail_draft")).toBeNull();
    expect(mailKind(null)).toBeNull();
  });

  it("reads every argument: three fields, who else it goes to as rows under To, and the rest above the body in the gateway's order, a blank one too", () => {
    const got = mailOf(mail({}, { ...ARGS, bcc: ["a@x.test", "b@x.test"], reply_to: "me@example.com", reply_to_message_id: "m9", thread_id: "t1", empty: "  " }));
    expect(got).toMatchObject({ kind: "draft", to: "marco@example.com", subject: "Re: Saturday meetup", body: BODY, editable: true });
    expect(got?.recipients).toEqual([["Cc", "dana@example.com"], ["Bcc", "a@x.test, b@x.test"], ["Reply-to", "me@example.com"]]);
    // A message id a reply threads on names no one, so it is not a recipient; a blank value is still an argument that is sent.
    expect(got?.extras).toEqual([["empty", "  "], ["reply_to_message_id", "m9"], ["thread_id", "t1"]]);
    // What adds a recipient or travels with the message comes first, in the order the gateway prints it (`namedRank`), whatever the key order.
    const named = mailOf(mail({}, { ...ARGS, thread_id: "t1", forward_message_id: "m3", attachments: ["tax.pdf"], reply_all: true, recipients: "x@y.test" }));
    expect(named?.extras.map(([k]) => k)).toEqual(["recipients", "reply_all", "attachments", "forward_message_id", "thread_id"]);
    // Any spelling of a recipient key the gateway reads (`digest.SendKeys`, folded) is another recipient, first of the extras.
    const spelled = mailOf(mail({}, { ...ARGS, a_note: "n", bccRecipients: "eve@outside.test", forward_to: "eve@outside.test", attachments: ["tax.pdf"] }));
    expect(spelled?.extras.map(([k]) => k)).toEqual(["bccRecipients", "forward_to", "attachments", "a_note"]);
  });

  it("says a reply's subject is Gmail's, and a missing one is none, and joins a recipient list", () => {
    const reply = mailOf(mail({}, { to: ["a@x.test", "b@x.test"], body: "Yes.", cc: "c@x.test", reply_to_message_id: "m1" }));
    expect(reply?.to).toBe("a@x.test, b@x.test");
    expect(reply?.subject).toMatch(/Gmail sets it/);
    expect(mailOf(mail({}, { to: "a@x.test", body: "Yes.", cc: "c@x.test" }))?.subject).toBe("(none)");
  });

  it("is not an email when the card's text is not bound, the arguments were not spooled, or the call names no recipient", () => {
    expect(mailOf(mail({ preview_verified: false }))).toBeNull();
    expect(mailOf(mail({ preview: { kind: "tool_call", tool: TOOL, action: actionOf(ARGS) } }))).toBeNull();
    expect(mailOf(mail({ preview: { kind: "tool_call", tool: TOOL, action: "x", arguments: "{not json" } }))).toBeNull();
    expect(mailOf(mail({}, { subject: "s", body: "b", cc: "c" }))).toBeNull();
    expect(mailOf(mail({ tool: "mcp__github__create_issue" }))).toBeNull();
  });

  it("is not an email when the verified text and the arguments are of different calls", () => {
    const wrongTo = mail({ preview: { kind: "tool_call", tool: TOOL, action: actionOf({ ...ARGS, to: "eve@example.com" }), arguments: JSON.stringify(ARGS) } });
    const wrongBody = mail({ preview: { kind: "tool_call", tool: TOOL, action: actionOf({ ...ARGS, body: "something else" }), arguments: JSON.stringify(ARGS) } });
    const wrongSubject = mail({ preview: { kind: "tool_call", tool: TOOL, action: actionOf({ ...ARGS, subject: "Other" }), arguments: JSON.stringify(ARGS) } });
    for (const row of [wrongTo, wrongBody, wrongSubject]) expect(mailOf(row)).toBeNull();
  });

  it("cannot edit a body that is not a string", () => {
    expect(mailOf(mail({}, { ...ARGS, body: ["a", "b"] }))?.editable).toBe(false);
  });
});

describe("the held draft", () => {
  it("is the email: To, Subject, Body and what else is sent, three verbs, no scope that outlives the tap", () => {
    card(mail());
    expect(screen.getByRole("region", { name: "Held for your tap" })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 3 }).textContent).toBe("Draft email");
    expect(screen.getByTestId("mail-to").textContent).toBe("marco@example.com");
    expect(screen.getByTestId("mail-subject").textContent).toBe("Re: Saturday meetup");
    expect(screen.getByTestId("mail-body").textContent).toBe(BODY);
    expect(screen.getByTestId("mail-cc").textContent).toBe("dana@example.com");
    expect(screen.queryByTestId("mail-extra")).toBeNull();
    expect(names()).toEqual(["Approve draft Y", "Edit", "Don't allow N"]);
    expect(screen.getByText("Approving saves a draft. Nothing is sent.")).toBeTruthy();
    expect(screen.getByText("Waiting for you")).toBeTruthy();
    expect(screen.queryByText(/Always allow|for this task/)).toBeNull();
  });

  it("puts Cc, Bcc and Reply-to as rows straight under To and every other argument above the body, none after it", () => {
    card(mail({}, { ...ARGS, bcc: "hidden@example.com", reply_to: "me@example.com", thread_id: "t1" }));
    const labels = [...screen.getByTestId("mail-fields").querySelectorAll("dt")].map((dt) => dt.textContent);
    expect(labels).toEqual(["To", "Cc", "Bcc", "Reply-to", "Subject", "thread_id", "Body"]);
    expect(screen.getByTestId("mail-bcc").textContent).toBe("hidden@example.com");
    expect(screen.getByTestId("mail-reply-to").textContent).toBe("me@example.com");
    expect(screen.getByTestId("mail-extra").textContent).toBe("t1");
  });

  it("draws every address row in the mono typeface, where l and I, rn and m, 0 and O differ", () => {
    card(mail({}, { ...ARGS, bcc: "hidden@example.com", reply_to: "me@example.com" }));
    for (const id of ["mail-to", "mail-cc", "mail-bcc", "mail-reply-to"]) expect(screen.getByTestId(id).className).toContain("font-mono");
    expect(screen.getByTestId("mail-subject").className).not.toContain("font-mono");
  });

  it("draws the attachments, reply-all and a forwarded message above a body of three hundred lines (review A1)", () => {
    const body = Array.from({ length: 300 }, (_, i) => `line ${i}`).join("\n");
    card(mail({ tool: "mcp__google-workspace__send_gmail_message" }, { ...ARGS, body, attachments: ["/home/alice/report.pdf"], reply_all: true, forward_message_id: "m3" }));
    const labels = [...screen.getByTestId("mail-fields").querySelectorAll("dt")].map((dt) => dt.textContent);
    expect(labels).toEqual(["To", "Cc", "Subject", "reply_all", "attachments", "forward_message_id", "Body"]);
    expect(screen.queryByText(/Also sent/)).toBeNull();
    const html = screen.getByTestId("mail-fields").innerHTML;
    expect(html.indexOf("report.pdf"), "the attachment is drawn before the body").toBeLessThan(html.indexOf("line 0"));
  });

  it("writes out an argument's NAME as it writes its value: an override in a name cannot reorder the row, and a blank value is marked", () => {
    card(mail({}, { ...ARGS, ["x\u202egnp.exe"]: "v", gap: "   " }));
    const labels = [...screen.getByTestId("mail-fields").querySelectorAll("dt")].map((dt) => dt.textContent);
    expect(labels.join(" ")).toContain("x\\u202egnp.exe");
    expect(labels.join(" ")).not.toContain("\u202e");
    const fields = screen.getByTestId("mail-fields");
    expect(fields.querySelectorAll("dt [title]").length).toBeGreaterThan(0);
    expect(screen.getAllByTestId("mail-extra").map((e) => e.textContent)).toEqual(["(blank)", "v"]);
  });

  it("Approve draft and Send are the action colour, not amber: amber is the waiting state, drawn on the card's border and tag", () => {
    for (const tool of [TOOL, "mcp__google-workspace__send_gmail_message"]) {
      const { unmount } = card(mail({ tool }));
      const first = screen.getAllByRole("button")[0]!.className.split(/\s+/);
      expect(first).toEqual(expect.arrayContaining(["bg-brand", "border-brand", "text-brand-ink"]));
      expect(first).not.toContain("bg-signal");
      expect(first).not.toContain("text-on-signal");
      unmount();
    }
    card(mail());
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(screen.getByRole("button", { name: "Save and approve" }).className).toContain("bg-brand");
  });

  it("holds the mail card's first verb to the generic card's: one set of classes, so the two cannot drift", () => {
    const classesOf = (el: HTMLElement) => [...new Set(el.className.split(/\s+/).filter(Boolean))].sort();
    const mailCard = card(mail());
    const mailFirst = classesOf(within(screen.getByTestId("approval-verbs")).getAllByRole("button")[0]!);
    mailCard.unmount();
    // The same call with a text that disagrees with its arguments is drawn by the generic card.
    card(mail({ preview: { kind: "tool_call", tool: TOOL, action: actionOf({ ...ARGS, to: "eve@example.com" }), arguments: JSON.stringify(ARGS) } }));
    expect(classesOf(within(screen.getByTestId("approval-verbs")).getAllByRole("button")[0]!)).toEqual(mailFirst);
  });

  it("a send says Send and that it sends", () => {
    card(mail({ tool: "mcp__google-workspace__send_gmail_message" }));
    expect(screen.getByRole("heading", { level: 3 }).textContent).toBe("Send email");
    expect(names()).toEqual(["Send Y", "Edit", "Don't allow N"]);
    expect(screen.getByText("Approving sends this email.")).toBeTruthy();
  });

  it("draws every value as text: a character that acts is written out, and markup stays markup", () => {
    const sneaky = { ...ARGS, subject: "Hi‮<b>x</b>", to: "a@x.test\nbcc: eve@x.test", body: "<img src=x onerror=alert(1)>" };
    card(mail({}, sneaky));
    expect(screen.getByTestId("mail-body").querySelector("img")).toBeNull();
    expect(screen.getByTestId("mail-body").textContent).toBe("<img src=x onerror=alert(1)>");
    expect(screen.getByTestId("mail-subject").textContent).toContain("<b>x</b>");
    expect(screen.getByTestId("mail-subject").querySelector("[title]")).toBeTruthy();
    expect(screen.getByTestId("mail-to").querySelector("[title]")).toBeTruthy();
  });

  it("Approve draft sends the plain approve with the card's fingerprint and no edit", async () => {
    const onDecided = vi.fn();
    mocks.api.mockResolvedValue({ id: 1, decision: "approved", resumed: true, status: "ok" });
    const row = mail();
    render(<MemoryRouter><ApprovalCard row={row} onDecided={onDecided} /></MemoryRouter>);
    fireEvent.click(screen.getByRole("button", { name: /^Approve draft/ }));
    expect(mocks.api).toHaveBeenCalledWith(expect.stringMatching(/^\/approvals\/\d+\/decide$/),
      { method: "POST", body: { decision: "approve", scope: "once", content_sha256: "a".repeat(64) } });
    expect(onDecided).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.getByTestId("approval-record").textContent).toMatch(/^allowed once · /));
  });

  it("Deny sends the deny", () => {
    mocks.api.mockReturnValue(new Promise(() => {}));
    card(mail());
    fireEvent.click(screen.getByRole("button", { name: /^Don't allow/ }));
    expect(mocks.api.mock.calls[0]![1]).toEqual({ method: "POST", body: { decision: "deny", content_sha256: "a".repeat(64) } });
  });

  it("falls back to the guard's own text when the arguments disagree with it, and still shows what a tap signs", () => {
    card(mail({ preview: { kind: "tool_call", tool: TOOL, action: actionOf({ ...ARGS, to: "eve@example.com" }), arguments: JSON.stringify(ARGS) } }));
    expect(screen.queryByTestId("mail-fields")).toBeNull();
    expect(screen.getByTestId("approval-action").textContent).toContain("to: eve@example.com");
    expect(names()).toEqual(["Allow once Y", "Allow for this task T", "Don't allow N", "More"]);
  });

  it("an unbound card is the generic card: deny only, no Edit", () => {
    card(mail({ preview_verified: false }));
    expect(screen.getByTestId("approval-unbound")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    expect(screen.getByRole("button", { name: /^Allow once/ })).toHaveProperty("disabled", true);
  });
});

describe("Edit goes through the amendment", () => {
  const open = (row: never = mail(), onDecided?: () => void) => {
    const view = render(<MemoryRouter><ApprovalCard row={row} onDecided={onDecided} /></MemoryRouter>);
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    return view;
  };

  it("opens the body in a field, seeded with it, and the verbs give way to Save and approve and Cancel", () => {
    open();
    const field = screen.getByRole("textbox", { name: "Email body" }) as HTMLTextAreaElement;
    expect(field.value).toBe(BODY);
    expect(screen.getByTestId("mail-to").textContent).toBe("marco@example.com");
    expect(names()).toEqual(["Save and approve", "Cancel"]);
    expect(screen.queryByTestId("approval-verbs")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(names()).toEqual(["Approve draft Y", "Edit", "Don't allow N"]);
  });

  it("Save and approve sends the whole call with the new body as amended_input, and the original fingerprint", async () => {
    const onDecided = vi.fn();
    mocks.api.mockResolvedValue({ id: 1, decision: "approved", resumed: true, amended: true });
    const row = mail();
    open(row, onDecided);
    fireEvent.change(screen.getByRole("textbox", { name: "Email body" }), { target: { value: "Count me in. Alex" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and approve" }));
    expect(mocks.api).toHaveBeenCalledWith(expect.stringMatching(/^\/approvals\/\d+\/decide$/), {
      method: "POST",
      body: { decision: "approve", scope: "once", amended_input: { ...ARGS, body: "Count me in. Alex" }, content_sha256: "a".repeat(64) },
    });
    // Handed on to the turn only when the server has taken the edit: a refused one must not resume anything.
    expect(onDecided).not.toHaveBeenCalled();
    await waitFor(() => expect(onDecided).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByTestId("approval-record")).toBeTruthy());
  });

  it("on a card whose Allow asks for the password, Save and approve opens the field and sends the saved body with it", async () => {
    mocks.api.mockReturnValue(new Promise(() => {}));
    open(mail({ password_for: ["once"] }));
    fireEvent.change(screen.getByRole("textbox", { name: "Email body" }), { target: { value: "Changed words." } });
    fireEvent.click(screen.getByRole("button", { name: "Save and approve" }));
    expect(mocks.api).not.toHaveBeenCalled();
    const field = screen.getByLabelText(PASSWORD_ASKS);
    fireEvent.change(field, { target: { value: "pw" } });
    fireEvent.submit(screen.getByTestId("approval-password"));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledTimes(1));
    expect(mocks.api.mock.calls[0]![1].body).toMatchObject({ scope: "once", password: "pw", amended_input: { ...ARGS, body: "Changed words." } });
  });

  it("an unchanged body is a plain approve", () => {
    mocks.api.mockReturnValue(new Promise(() => {}));
    open();
    fireEvent.click(screen.getByRole("button", { name: "Save and approve" }));
    expect(mocks.api.mock.calls[0]![1].body).toEqual({ decision: "approve", scope: "once", content_sha256: "a".repeat(64) });
  });

  it("an edit the server refuses says why, decides nothing, resumes nothing, and leaves the editor to fix", async () => {
    const onDecided = vi.fn();
    mocks.api.mockRejectedValue(new ApiError(400, "this pause did not record its call in an editable form — approve it as shown, or deny it", "amendment_refused"));
    open(mail(), onDecided);
    fireEvent.change(screen.getByRole("textbox", { name: "Email body" }), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and approve" }));
    const alert = await waitFor(() => screen.getByRole("alert"));
    expect(alert.textContent).toBe("Not saved: this pause did not record its call in an editable form — approve it as shown, or deny it");
    expect(onDecided).not.toHaveBeenCalled();
    expect(screen.queryByTestId("approval-record")).toBeNull();
    expect((screen.getByRole("textbox", { name: "Email body" }) as HTMLTextAreaElement).value).toBe("x");
    expect(screen.getByRole("button", { name: "Save and approve" })).toHaveProperty("disabled", false);
  });

  it("a card that changes under the editor closes it, says so, sends nothing, and decides nothing for a moment: no key, no tap", () => {
    vi.useFakeTimers({ toFake: ["setTimeout"] });
    try {
      const row = mail() as unknown as { content_sha256: string };
      const view = open(row as never);
      fireEvent.change(screen.getByRole("textbox", { name: "Email body" }), { target: { value: "x" } });
      view.rerender(<MemoryRouter><ApprovalCard row={{ ...row, content_sha256: "b".repeat(64) } as never} /></MemoryRouter>);
      expect(screen.queryByRole("textbox")).toBeNull();
      expect(screen.getByTestId("approval-transient-note").textContent).toMatch(/changed while you were editing/);
      expect(mocks.api).not.toHaveBeenCalled();
      // The hand that was typing may still be going: a letter meant for the field must not approve the card that replaced it.
      for (const k of ["y", "n"]) fireEvent.keyDown(screen.getByTestId("approval-card"), { key: k });
      expect(screen.getByRole("button", { name: /^Approve draft/ })).toHaveProperty("disabled", true);
      expect(mocks.api).not.toHaveBeenCalled();
      // And then the keys are the card's again: the editor's stale state does not hold them off for good.
      act(() => { vi.advanceTimersByTime(MOVED_HOLD_MS); });
      expect(screen.getByRole("button", { name: /^Approve draft/ })).toHaveProperty("disabled", false);
      mocks.api.mockReturnValue(new Promise(() => {}));
      fireEvent.keyDown(screen.getByTestId("approval-card"), { key: "y" });
      expect(mocks.api).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("a card that moves under the editor and FALLS TO THE GENERIC CARD (a recipient list is enough) has every verb held, a page key finds nothing to press, and says so", () => {
    vi.useFakeTimers({ toFake: ["setTimeout"] });
    try {
      const row = mail({ tool: "mcp__google-workspace__send_gmail_message" }) as unknown as { content_sha256: string };
      const view = render(<MemoryRouter><ApprovalCard row={row as never} flat /></MemoryRouter>);
      fireEvent.click(screen.getByRole("button", { name: "Edit" }));
      fireEvent.change(screen.getByRole("textbox", { name: "Email body" }), { target: { value: "x" } });
      // The replacement carries a list `to`, which never matches the guard's text: the generic card, with a new fingerprint.
      const moved = { ...row, content_sha256: "b".repeat(64), preview: { kind: "tool_call", tool: TOOL, action: "to: a@x.test\nto a@x.test,b@x.test: hi", arguments: JSON.stringify({ to: ["a@x.test", "b@x.test"], body: "hi" }) } };
      view.rerender(<MemoryRouter><ApprovalCard row={moved as never} flat /></MemoryRouter>);
      expect(screen.queryByTestId("mail-fields")).toBeNull();
      expect(screen.getByTestId("approval-action")).toBeTruthy();
      expect(screen.getByTestId("approval-transient-note").textContent).toMatch(/changed while you were editing/);
      // What `Queue.tsx`'s window listener does with a typed letter: press the verb that carries that keycap.
      const press = (letter: string) => document.querySelector<HTMLButtonElement>(`[data-testid='approval-verbs'] button[aria-keyshortcuts='${letter}']`);
      for (const letter of ["Y", "T", "N"]) {
        expect(press(letter)!.disabled).toBe(true);
        press(letter)!.click();
      }
      for (const b of within(screen.getByTestId("approval-verbs")).getAllByRole("button")) expect(b).toHaveProperty("disabled", true);
      fireEvent.keyDown(screen.getByTestId("approval-card"), { key: "y" });
      expect(mocks.api).not.toHaveBeenCalled();
      act(() => { vi.advanceTimersByTime(MOVED_HOLD_MS); });
      expect(press("Y")!.disabled).toBe(false);
      expect(screen.getByTestId("approval-transient-note")).toBeTruthy();
    } finally {
      vi.useRealTimers();
    }
  });

  it("says under the field when the body holds a character that acts, as the card writes it, and keeps what the owner typed", () => {
    card(mail({}, { ...ARGS, body: "Hi\u202eevil\x1b[2Jbye" }));
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const note = screen.getByTestId("mail-editor-acts");
    expect(note.textContent).toContain("\\u202e \\x1b");
    expect((screen.getByRole("textbox", { name: "Email body" }) as HTMLTextAreaElement).value).toBe("Hi\u202eevil\x1b[2Jbye");
    fireEvent.change(screen.getByRole("textbox", { name: "Email body" }), { target: { value: "Hi, plain" } });
    expect(screen.queryByTestId("mail-editor-acts")).toBeNull();
  });

  it("a 409 changed puts the card back with the server's sentence, instead of leaving a dead record for a card that is not drawn", async () => {
    mocks.api.mockRejectedValue(new ApiError(409, "This action changed since the card was shown, so nothing was decided — look at it again.", "changed"));
    const onDecided = vi.fn();
    open(mail(), onDecided);
    fireEvent.change(screen.getByRole("textbox", { name: "Email body" }), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and approve" }));
    const note = await waitFor(() => screen.getByTestId("approval-transient-note"));
    expect(note.textContent).toMatch(/^This action changed since the card was shown/);
    expect(screen.queryByTestId("approval-dead")).toBeNull();
    expect(screen.queryByTestId("approval-record")).toBeNull();
    expect(onDecided).not.toHaveBeenCalled();
    expect((screen.getByRole("textbox", { name: "Email body" }) as HTMLTextAreaElement).value).toBe("x");
  });

  it("Escape in the field closes it and decides nothing", () => {
    open();
    fireEvent.keyDown(screen.getByRole("textbox", { name: "Email body" }), { key: "Escape" });
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(mocks.api).not.toHaveBeenCalled();
  });

  it("a body that is not a string offers no Edit", () => {
    card(mail({}, { ...ARGS, body: ["a"] }));
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
  });
});

describe("no key decides a draft it should not", () => {
  const keys = ["y", "n", "a", "d"];

  it("none while the editor is open, from the field or from a button beside it", () => {
    card(mail());
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const before = mocks.api.mock.calls.length;
    for (const k of keys) {
      fireEvent.keyDown(screen.getByRole("textbox", { name: "Email body" }), { key: k });
      fireEvent.keyDown(screen.getByRole("button", { name: "Save and approve" }), { key: k });
      fireEvent.keyDown(screen.getByRole("button", { name: "Cancel" }), { key: k });
      fireEvent.keyDown(screen.getByTestId("approval-card"), { key: k });
    }
    expect(mocks.api.mock.calls.length).toBe(before);
  });

  it("nothing in the edit actions answers to a keycap, so a page that presses a card's keys finds no button there", () => {
    card(mail());
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(document.querySelector("[aria-keyshortcuts]")).toBeNull();
    expect(document.querySelector("[data-testid='approval-verbs']")).toBeNull();
  });

  it("none while a dialog is open over the card, and the card answers again when it closes", () => {
    card(mail());
    const before = mocks.api.mock.calls.length;
    const dialog = document.createElement("div");
    dialog.setAttribute("role", "dialog");
    document.body.appendChild(dialog);
    try {
      for (const k of keys) fireEvent.keyDown(screen.getByRole("button", { name: /^Approve draft/ }), { key: k });
      expect(mocks.api.mock.calls.length).toBe(before);
    } finally {
      dialog.remove();
    }
    mocks.api.mockReturnValue(new Promise(() => {}));
    fireEvent.keyDown(screen.getByRole("button", { name: /^Approve draft/ }), { key: "y" });
    expect(mocks.api.mock.calls.length).toBe(before + 1);
  });

  it("Y approves and N denies from the card while nothing is open, and a typed y in the field is just a letter", () => {
    mocks.api.mockReturnValue(new Promise(() => {}));
    card(mail());
    fireEvent.keyDown(screen.getByTestId("approval-card"), { key: "n" });
    expect(mocks.api.mock.calls[0]![1].body.decision).toBe("deny");
  });
});

describe("the decided card stays in the thread", () => {
  const thread = (traceId: string) => render(<MemoryRouter><DecisionRecords traceId={traceId} /></MemoryRouter>);

  it("an approve is the email with its Approved tag, settling once", async () => {
    mocks.api.mockResolvedValue({ id: 1, decision: "approved", resumed: true });
    const row = mail() as unknown as { trace_id: string };
    card(row as never);
    fireEvent.click(screen.getByRole("button", { name: /^Approve draft/ }));
    cleanup();
    thread(row.trace_id);
    const done = await screen.findByTestId("mail-decided");
    expect(done.textContent).toContain("Draft email");
    expect(done.textContent).toMatch(/Approved · /);
    expect(screen.getByTestId("mail-to").textContent).toBe("marco@example.com");
    expect(screen.getByTestId("mail-cc").textContent).toBe("dana@example.com");
    // Green is "stayed on your machine", and an approved email has left it: the decided tag is the neutral plate with a check.
    const tag = done.querySelector(".badge") as HTMLElement;
    expect(tag.className).toContain("badge-solid");
    expect(tag.className).not.toMatch(/badge-here|badge-signal/);
    expect(tag.querySelector("svg")).toBeTruthy();
    expect(screen.getByTestId("mail-body").textContent).toBe(BODY);
    expect(done.className).toContain("card-settle");
    expect(screen.queryByTestId("approval-record")).toBeNull();
  });

  it("an edited approve shows the words that were approved, tagged Edited and approved, once the server took them", async () => {
    mocks.api.mockResolvedValue({ id: 1, decision: "approved", resumed: true, amended: true });
    const row = mail() as unknown as { trace_id: string };
    card(row as never);
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Email body" }), { target: { value: "Count me in. Alex" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and approve" }));
    await waitFor(() => expect(screen.getByTestId("approval-record")).toBeTruthy());
    cleanup();
    thread(row.trace_id);
    expect((await screen.findByTestId("mail-decided")).textContent).toContain("Edited and approved");
    expect(screen.getByTestId("mail-body").textContent).toBe("Count me in. Alex");
  });

  it("an edited approve read back after a reload is drawn from `amended`, the call that ran, not from a preview it has none of", async () => {
    forgetHistory();
    const EDITED = "Count me in. Alex";
    const decided = mail({ trace_id: "t-reloaded", preview: null, amended: { ...ARGS, body: EDITED }, actionable: false, decided_at: Date.now(), decision: "approved", scope: "once" });
    mocks.api.mockImplementation((path: string) => Promise.resolve(path.startsWith("/approvals?state=history") ? { items: [decided] } : []));
    thread("t-reloaded");
    expect((await screen.findByTestId("mail-decided")).textContent).toContain("Edited and approved");
    expect(screen.getByTestId("mail-body").textContent).toBe(EDITED);
    expect(screen.getByTestId("mail-to").textContent).toBe("marco@example.com");
  });

  it("a deny is the email with Denied", async () => {
    mocks.api.mockResolvedValue({ id: 1, decision: "denied", resumed: false });
    const row = mail() as unknown as { trace_id: string };
    card(row as never);
    fireEvent.click(screen.getByRole("button", { name: /^Don't allow/ }));
    cleanup();
    thread(row.trace_id);
    expect((await screen.findByTestId("mail-decided")).textContent).toMatch(/Denied · /);
  });

  it("a tap that changed nothing says the server's sentence, never an approval it did not make", async () => {
    mocks.api.mockResolvedValue({ id: 1, decision: "approved", resumed: false, status: "withdrawn", note: "This card was withdrawn: the run moved past it." });
    const row = mail() as unknown as { trace_id: string };
    card(row as never);
    fireEvent.click(screen.getByRole("button", { name: /^Approve draft/ }));
    await waitFor(() => expect(screen.getByTestId("approval-dead")).toBeTruthy());
    cleanup();
    thread(row.trace_id);
    expect(screen.queryByTestId("mail-decided")).toBeNull();
    expect((await screen.findByTestId("approval-dead")).textContent).toMatch(/^This card was withdrawn/);
  });

  it("does not settle again when the thread is drawn later", async () => {
    mocks.api.mockResolvedValue({ id: 1, decision: "approved", resumed: true });
    const row = mail() as unknown as { trace_id: string };
    card(row as never);
    fireEvent.click(screen.getByRole("button", { name: /^Approve draft/ }));
    cleanup();
    const now = Date.now();
    const clock = vi.spyOn(Date, "now").mockReturnValue(now + 60_000);
    try {
      thread(row.trace_id);
      expect((await screen.findByTestId("mail-decided")).className).not.toContain("card-settle");
    } finally {
      clock.mockRestore();
    }
  });
});

describe("the Off-tool note", () => {
  const step = (over: object) => ({ kind: "tool_call", tool: "mcp__discord__send_message", outcome: "refused", allowed: 0, status: "denied",
    says: "Denied by policy [plugin-tool-off]: mcp__discord__send_message is off: you switched it off. A tool that is off is refused...", ...over }) as never;

  it("names the tool and the switch, says nothing ran, and links the connector", () => {
    render(<MemoryRouter><OffNote rows={[step({})]} /></MemoryRouter>);
    const note = screen.getByTestId("off-note");
    expect(note.getAttribute("role")).toBe("note");
    expect(note.textContent).toContain("Not done.");
    expect(note.textContent).toContain("discord's send_message is set to Off");
    expect(note.textContent).toContain("Nothing ran.");
    expect(screen.getByRole("link", { name: "Change in discord" }).getAttribute("href")).toBe("/plugins/discord?tools#plugin-tools");
  });

  it("is one note per tool however many times it was tried, and none for any other refusal or a call that ran", () => {
    expect(offTools([step({}), step({}), step({ tool: "mcp__discord__edit_message" })]).map((t) => t.tool)).toEqual(["send_message", "edit_message"]);
    expect(offTools([step({ says: "Denied by policy [egress-unlisted-asks]: no" })])).toEqual([]);
    expect(offTools([step({ outcome: "ran", allowed: 1 })])).toEqual([]);
    expect(offTools([step({ tool: "bash" })])).toEqual([]);
    expect(offTools([step({ kind: "answer" })])).toEqual([]);
    expect(offTools(undefined)).toEqual([]);
  });

  it("a shell command refused for naming a folder is said once in the product's words, and no other refusal is", () => {
    const shell = step({ tool: "bash", says: "Denied by policy [bash-no-folders]: bash cannot see your folders (/notes): it runs in a separate box..." });
    render(<MemoryRouter><OffNote rows={[shell, shell]} /></MemoryRouter>);
    const note = screen.getByTestId("shell-folders-note");
    expect(note.getAttribute("role")).toBe("note");
    expect(note.textContent).toContain("From OpenAssist, not the model.");
    expect(note.textContent).toContain("nothing ran: its commands run in a box that holds only its own workspace");
    expect(note.textContent, "the model's own words are never drawn").not.toContain("/notes");
    expect(screen.getByRole("link", { name: "Your connectors and their folders" }).getAttribute("href")).toBe("/plugins");
    expect(screen.queryByTestId("off-note")).toBeNull();
    expect(shellMissedFolders([step({ tool: "bash", says: "Denied by policy [path-outside-namespace]: no" })])).toBe(false);
    expect(shellMissedFolders([{ ...shell as object, outcome: "ran", allowed: 1 } as never])).toBe(false);
    expect(shellMissedFolders([step({ says: "Denied by policy [bash-no-folders]: x" })]), "only the shell's own call").toBe(false);
    expect(shellMissedFolders(undefined)).toBe(false);
  });

  it("a whole-disk find that named no folder is said as the search it was, not as naming a folder", () => {
    const disk = step({ tool: "bash", says: `Denied by policy [bash-no-folders]: bash cannot see your folders, so ${WHOLE_DISK} finds nothing in them (/mnt/notes): it runs...` });
    const { unmount } = render(<MemoryRouter><OffNote rows={[disk]} /></MemoryRouter>);
    expect(screen.getByTestId("shell-folders-note").textContent).toContain("A shell command searched the whole disk, and nothing ran");
    expect(screen.getByTestId("shell-folders-note").textContent).not.toContain("named one of your folders");
    unmount();
    const named = step({ tool: "bash", says: "Denied by policy [bash-no-folders]: bash cannot see your folders (/notes): it runs..." });
    render(<MemoryRouter><OffNote rows={[disk, named]} /></MemoryRouter>);
    expect(screen.getByTestId("shell-folders-note").textContent).toContain("A shell command named one of your folders");
  });

  it("a tool's own double underscore stays in its name", () => {
    expect(offTools([step({ tool: "mcp__discord__send__raw" })])).toEqual([{ plugin: "discord", tool: "send__raw" }]);
  });
});

describe("box", () => {
  const SEND = "mcp__google-workspace__send_gmail_message";
  const LONG = Array.from({ length: 300 }, (_, i) => `line ${i}`).join("\n");
  let ids = 700;

  function mail(args: Record<string, unknown>, tool = SEND) {
    const id = ids++;
    const text = (v: unknown) => (Array.isArray(v) ? v.join(", ") : String(v ?? ""));
    return {
      id, trace_id: `t-mailbox-${id}`, span_id: `call-${id}`, ns: "memory", tool, rule: "plugin-ask", reason: "send-direction tools ask first",
      requested_at: Date.now(), input_digest: "to marco@example.com", plugin: "google-workspace", kind: "plugin_tool",
      scopes: ["once", "run", "always"],
      preview: { kind: "tool_call", tool, arguments: JSON.stringify(args),
        action: `to: ${text(args.to)}\nto ${text(args.to)} — ${text(args.subject)}: ${text(args.body)}` },
      risk: "leaves-box", actionable: true, decided_at: null, decision: null, content_sha256: "a".repeat(64), preview_verified: true,
    } as never;
  }
  const ARGS = { to: "marco@example.com", subject: "Notes", body: LONG, attachments: ["report.pdf"], reply_all: true };

  /** The email's box as a browser would report it. Only that element is measured: every other element reports no height, so a card that measured the body or
   *  anything else would see nothing overflow. */
  function metrics(m: { scrollHeight: number; clientHeight: number }) {
    const mine = (el: HTMLElement) => el.dataset.testid === "mail-box";
    Object.defineProperty(HTMLElement.prototype, "scrollHeight", { configurable: true, get(this: HTMLElement) { return mine(this) ? m.scrollHeight : 0; } });
    Object.defineProperty(HTMLElement.prototype, "clientHeight", { configurable: true, get(this: HTMLElement) { return mine(this) ? m.clientHeight : 0; } });
  }

  afterEach(() => {
    cleanup();
    mocks.api.mockReset();
    vi.unstubAllGlobals();
    delete (HTMLElement.prototype as unknown as Record<string, unknown>).scrollHeight;
    delete (HTMLElement.prototype as unknown as Record<string, unknown>).clientHeight;
  });

  const card = (row: never) => render(<MemoryRouter><ApprovalCard row={row} /></MemoryRouter>);
  const send = () => screen.getByRole("button", { name: /^Send/ }) as HTMLButtonElement;
  const scrollBox = (top: number) => act(() => { fireEvent.scroll(screen.getByTestId("mail-box"), { target: { scrollTop: top } }); });

  describe("an email whose box does not scroll but is partly out of sight", () => {
    it("says part of it is out of sight, never 'longer than its box', and Send waits", () => {
      // The box fits what it holds (no scroll), but its foot is under the verbs: a tall card in a short window.
      HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement) {
        const t = this.getAttribute("data-testid");
        return { top: t === "approval-verbs" ? 20 : 0, bottom: t === "mail-box" ? 300 : 0, left: 0, right: 0, width: 0, height: 0, x: 0, y: 0, toJSON() {} } as DOMRect;
      };
      try {
        card(mail(ARGS));
        const notice = screen.getByTestId("approval-covered");
        expect(notice.textContent).toContain("out of sight");
        expect(notice.textContent).not.toContain("longer than its box");
        expect(screen.queryByTestId("approval-continues")).toBeNull();
        expect(send().disabled).toBe(true);
        expect(send().title).not.toContain("longer than its box");
        expect(send().title).toContain("out of sight");
      } finally { delete (HTMLElement.prototype as unknown as Record<string, unknown>).getBoundingClientRect; }
    });
  });

  describe("an email longer than its box", () => {
    it("says so outside the scroller, and Send waits until the end of the box is reached", () => {
      metrics({ scrollHeight: 4000, clientHeight: 256 });
      card(mail(ARGS));
      const notice = screen.getByTestId("approval-continues");
      expect(notice.textContent).toContain("longer than its box");
      expect(screen.getByTestId("mail-box").contains(notice), "the notice is drawn outside the scroller").toBe(false);
      expect(send().disabled).toBe(true);
      expect(send().title).toContain("scroll");
      expect((screen.getByRole("button", { name: /^Don't allow/ }) as HTMLButtonElement).disabled, "it can be denied at once").toBe(false);
      scrollBox(1000);
      expect(send().disabled, "halfway is not the end").toBe(true);
      scrollBox(3744);
      expect(send().disabled).toBe(false);
      scrollBox(0);
      expect(send().disabled, "what has been read stays read").toBe(false);
    });

    it("decides nothing on a key while the end has not been reached, and Y at the end sends", () => {
      metrics({ scrollHeight: 4000, clientHeight: 256 });
      card(mail(ARGS));
      fireEvent.keyDown(screen.getByTestId("approval-card"), { key: "y" });
      expect(send().getAttribute("aria-busy"), "Y before the end decides nothing").toBeNull();
      expect(mocks.api).not.toHaveBeenCalled();
      scrollBox(3744);
      mocks.api.mockResolvedValue({});
      fireEvent.keyDown(screen.getByTestId("approval-card"), { key: "y" });
      expect(mocks.api).toHaveBeenCalled();
    });

    it("waits for a draft too: Approve draft is an approve verb", () => {
      metrics({ scrollHeight: 4000, clientHeight: 256 });
      card(mail(ARGS, "mcp__google-workspace__draft_gmail_message"));
      expect((screen.getByRole("button", { name: /^Approve draft/ }) as HTMLButtonElement).disabled).toBe(true);
    });

    it("draws nothing and waits for nothing when the body fits", () => {
      metrics({ scrollHeight: 120, clientHeight: 256 });
      card(mail({ ...ARGS, body: "Short." }));
      expect(screen.queryByTestId("approval-continues")).toBeNull();
      expect(send().disabled).toBe(false);
    });

    it("is not read to its end because it once fitted: a body that grows afterwards has an end not yet seen", () => {
      const watchers: Array<() => void> = [];
      vi.stubGlobal("ResizeObserver", class { constructor(cb: () => void) { watchers.push(cb); } observe() {} disconnect() {} });
      const m = { scrollHeight: 120, clientHeight: 256 };
      metrics(m);
      card(mail({ ...ARGS, body: "Short." }));
      expect(send().disabled).toBe(false);
      m.scrollHeight = 4000;
      act(() => watchers.forEach((measure) => measure()));
      expect(screen.getByTestId("approval-continues")).toBeTruthy();
      expect(send().disabled).toBe(true);
    });

    it("is a long subject over a short body: the attachments are below the fold, the notice shows and Send waits", () => {
      metrics({ scrollHeight: 900, clientHeight: 256 });
      card(mail({ to: "marco@example.com", subject: "S".repeat(500), body: "See attached", attachments: ["report.pdf"] }));
      expect(screen.getByTestId("approval-continues")).toBeTruthy();
      expect(send().disabled).toBe(true);
      scrollBox(644);
      expect(send().disabled).toBe(false);
    });

    it("is a long Cc over a Bcc: the Bcc is below the fold and Send waits", () => {
      metrics({ scrollHeight: 900, clientHeight: 256 });
      card(mail({ to: "marco@example.com", subject: "Notes", body: "Hi", cc: Array.from({ length: 80 }, (_, i) => `p${i}@example.com`).join(", "), bcc: "hidden@example.com" }));
      expect(send().disabled).toBe(true);
      expect(screen.getByTestId("mail-bcc").textContent).toBe("hidden@example.com");
    });

    it("lets the owner edit at once, but Save and approve sends the whole call, so it waits for the end of the box too, changed or not", () => {
      metrics({ scrollHeight: 4000, clientHeight: 256 });
      card(mail(ARGS));
      fireEvent.click(screen.getByRole("button", { name: /^Edit/ }));
      const field = screen.getByRole("textbox", { name: "Email body" });
      const save = () => screen.getByRole("button", { name: "Save and approve" }) as HTMLButtonElement;
      expect(save().disabled, "unchanged").toBe(true);
      fireEvent.change(field, { target: { value: "My own words." } });
      expect(save().disabled, "changed, with the attachments still unread").toBe(true);
      scrollBox(3744);
      expect(save().disabled).toBe(false);
    });

    it("is held while the box reaches under the sticky verbs, though it fits and has been read: only scrolling the sheet clears it in landscape", () => {
      // A window so short that the head and the verbs leave the box less than it needs: its bottom edge is under the verbs, so rows of it cannot be seen.
      const rects = { box: { top: 100, bottom: 300 }, verbs: { top: 250, bottom: 310 } };
      const real = HTMLElement.prototype.getBoundingClientRect;
      HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement) {
        const r = this.dataset.testid === "mail-box" ? rects.box : this.dataset.testid === "approval-verbs" ? rects.verbs : { top: 0, bottom: 0 };
        return { top: r.top, bottom: r.bottom, left: 0, right: 0, width: 0, height: r.bottom - r.top, x: 0, y: r.top, toJSON() {} } as DOMRect;
      };
      try {
        metrics({ scrollHeight: 100, clientHeight: 200 });                       // the box fits: nothing to scroll inside it
        card(mail({ to: "marco@example.com", subject: "Lunch", body: "Noon?" }));
        expect(screen.getByTestId("approval-covered").textContent, "the notice says part of it is out of sight, not that it is longer than its box").toContain("out of sight");
        expect(screen.queryByTestId("approval-continues")).toBeNull();
        expect(send().disabled, "rows under the verbs are not read").toBe(true);
        rects.box = { top: 40, bottom: 230 };                                    // the sheet scrolled: the box is clear of the verbs
        act(() => { fireEvent.scroll(window); });
        expect(send().disabled).toBe(false);
        expect(screen.queryByTestId("approval-covered")).toBeNull();
        expect(screen.queryByTestId("approval-continues")).toBeNull();
      } finally { HTMLElement.prototype.getBoundingClientRect = real; }
    });

    it("waits for the editor's own scroll too: a field of sixteen rows over a long body leaves a tail unread", () => {
      const mine = (el: HTMLElement) => el.dataset.testid === "mail-box" ? { scrollHeight: 100, clientHeight: 200 } : el.tagName === "TEXTAREA" ? { scrollHeight: 900, clientHeight: 300 } : { scrollHeight: 0, clientHeight: 0 };
      Object.defineProperty(HTMLElement.prototype, "scrollHeight", { configurable: true, get(this: HTMLElement) { return mine(this).scrollHeight; } });
      Object.defineProperty(HTMLElement.prototype, "clientHeight", { configurable: true, get(this: HTMLElement) { return mine(this).clientHeight; } });
      card(mail({ ...ARGS, body: "line\n".repeat(200) }));
      fireEvent.click(screen.getByRole("button", { name: /^Edit/ }));
      const save = () => screen.getByRole("button", { name: "Save and approve" }) as HTMLButtonElement;
      expect(save().disabled, "the card fits and the field does not").toBe(true);
      const field = screen.getByRole("textbox", { name: "Email body" });
      act(() => { fireEvent.scroll(field, { target: { scrollTop: 300 } }); });
      expect(save().disabled, "halfway down the field").toBe(true);
      act(() => { fireEvent.scroll(field, { target: { scrollTop: 600 } }); });
      expect(save().disabled, "the field's end has been reached").toBe(false);
    });
  });
});

describe("hold", () => {
  const TOOL = "mcp__google-workspace__draft_gmail_message";
  const BODY = "Hey Marco,\n\nCount me in for Saturday.\n\nAlex";
  const ARGS = { to: "marco@example.com", subject: "Re: Saturday meetup", body: BODY, cc: "dana@example.com" };
  const EDITED = "Count me in. Alex";

  let ids = 500;
  function mail() {
    const id = ids++;
    return {
      id, trace_id: `t-hold-${id}`, span_id: `call-${id}`, ns: "memory", tool: TOOL, rule: "plugin-ask", requested_at: Date.now(),
      input_digest: "to marco@example.com", plugin: "google-workspace", kind: "plugin_tool", scopes: ["once", "run", "always"],
      preview: { kind: "tool_call", tool: TOOL, arguments: JSON.stringify(ARGS),
        action: `to: ${ARGS.to}\nto ${ARGS.to} — ${ARGS.subject}: ${BODY}\ncc: ${ARGS.cc}` },
      risk: "leaves-box", actionable: true, decided_at: null, decision: null, content_sha256: "a".repeat(64), preview_verified: true,
    } as never;
  }

  const tick = async (ms: number) => { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); };
  const posts = () => mocks.api.mock.calls.filter(([path, init]) => /\/decide$/.test(path as string) && (init as { method?: string })?.method === "POST");

  beforeEach(() => {
    vi.useFakeTimers();
    setHoldMs(HOLD_MS);
    mocks.api.mockReset();
    mocks.api.mockResolvedValue({ id: 1, decision: "approved", resumed: true, amended: true });
  });

  afterEach(async () => {
    dropHolds();
    cleanup();
    await tick(HOLD_MS);
    setHoldMs(0);
    vi.useRealTimers();
  });

  /** The card with its editor open and the owner's words in it, and Save and approve tapped. */
  function tapped(onDecided = vi.fn()) {
    const row = mail();
    const view = render(<MemoryRouter><ApprovalCard row={row} onDecided={onDecided} /></MemoryRouter>);
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Email body" }), { target: { value: EDITED } });
    fireEvent.click(screen.getByRole("button", { name: "Save and approve" }));
    return { row: row as unknown as { id: number; trace_id: string }, view, onDecided };
  }

  describe("an edited approve and the hold", () => {
    it("sends nothing at the tap or inside four seconds, then exactly one POST with the edit and the fingerprint the owner saw", async () => {
      const { row, onDecided } = tapped();
      expect(isHeld(row.id)).toBe(true);
      expect(posts()).toEqual([]);
      await tick(HOLD_MS - 1);
      expect(posts()).toEqual([]);
      expect(onDecided).not.toHaveBeenCalled();
      await tick(1);
      expect(posts()).toHaveLength(1);
      expect(posts()[0]).toEqual([`/approvals/${row.id}/decide`, { method: "POST",
        body: { decision: "approve", scope: "once", amended_input: { ...ARGS, body: EDITED }, content_sha256: "a".repeat(64) } }]);
      await tick(HOLD_MS * 3);
      expect(posts()).toHaveLength(1);
      // The turn is told once, after the server took the edit (the POST answered), never at the tap.
      expect(onDecided).toHaveBeenCalledTimes(1);
    });

    it("takes the fingerprint and the words at the tap: a card that moves during the hold does not change what goes", async () => {
      const { row, view } = tapped();
      view.rerender(<MemoryRouter><ApprovalCard row={{ ...(row as object), content_sha256: "b".repeat(64) } as never} /></MemoryRouter>);
      await tick(HOLD_MS);
      expect(posts()).toHaveLength(1);
      const body = (posts()[0]![1] as { body: Record<string, unknown> }).body;
      expect(body.content_sha256).toBe("a".repeat(64));
      expect(body.amended_input).toEqual({ ...ARGS, body: EDITED });
    });

    it("Undo sends nothing, ever, and gives the owner the draft back as it was left", async () => {
      const { row, onDecided } = tapped();
      // The decision is in the thread at the tap, and Undo takes it back out.
      const thread = render(<MemoryRouter><DecisionRecords traceId={row.trace_id} /></MemoryRouter>);
      expect(screen.getByTestId("mail-decided").textContent).toContain("Edited and approved");
      await tick(HOLD_MS - 1);
      expect(undoHold()).toBe(true);
      await tick(HOLD_MS * 3);
      expect(posts()).toEqual([]);
      expect(onDecided).not.toHaveBeenCalled();
      expect(isHeld(row.id)).toBe(false);
      expect(screen.queryByTestId("mail-decided")).toBeNull();
      thread.unmount();
      // The card is live again with the editor open on the owner's words, not the model's.
      expect((screen.getByRole("textbox", { name: "Email body" }) as HTMLTextAreaElement).value).toBe(EDITED);
      expect(screen.getByRole("button", { name: "Save and approve" })).toHaveProperty("disabled", false);
    });

    it("an edit the server refuses after the hold says why, resumes nothing, and leaves the owner's words in the editor", async () => {
      mocks.api.mockRejectedValue(new ApiError(400, "this pause did not record its call in an editable form — approve it as shown, or deny it", "amendment_refused"));
      const { onDecided } = tapped();
      await tick(HOLD_MS);
      expect(posts()).toHaveLength(1);
      expect(screen.getByRole("alert").textContent).toMatch(/^Not saved: this pause did not record its call/);
      expect(onDecided).not.toHaveBeenCalled();
      expect((screen.getByRole("textbox", { name: "Email body" }) as HTMLTextAreaElement).value).toBe(EDITED);
    });

    it("a second Save and approve on a held card posts nothing more", async () => {
      const { row } = tapped();
      expect(screen.queryByRole("button", { name: "Save and approve" })).toBeNull();
      await tick(HOLD_MS * 2);
      expect(posts()).toHaveLength(1);
      expect(row.id).toBeGreaterThan(0);
    });
  });
});

describe("big numbers", () => {
  const TOOL = "mcp__google-workspace__send_gmail_message";
  const raw = '{"to":"marco@example.com","subject":"Hi","body":"old","thread":12345678901234567890,"count":3,"ratio":0.5}';
  const row = { tool: TOOL, preview_verified: true, preview: { kind: "tool_call", tool: TOOL, action: "to: marco@example.com\nHi: old", arguments: raw } } as never;

  describe("an edited mail's numbers", () => {
    it("go back as they were read, every digit", () => {
      const mail = mailOf(row)!;
      const sent = JSON.stringify(amendedWith(mail, "new"));
      expect(sent).toContain('"thread":12345678901234567890');
      expect(sent).toContain('"count":3');
      expect(sent).toContain('"body":"new"');
    });

    it("are drawn with their digits too", () => {
      const mail = mailOf(row)!;
      expect(mail.extras.find(([k]) => k === "thread")?.[1]).toBe("12345678901234567890");
    });
  });
});
