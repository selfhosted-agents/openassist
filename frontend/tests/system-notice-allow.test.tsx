/* A write the gate refused because its folder is read-only: the notice under the answer names the folder by its real path and offers "Allow changes in <folder>", which
 * widens exactly that folder, on the owner's click, through the Folders setting's own route (`PUT /plugins/{name}/settings`). The folder is the server's, never the model's
 * words. The route is a fake behind the mocked client; synthetic paths. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../src/kernel/lib/api";
import { noticesOf, SystemNotices, tryAgainText } from "../src/surfaces/chat/SystemNotice";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

const NOTES = "/Users/example/notes";
const FOLDERS = [
  { path: "/mnt", mode: "rw", ceiling: "rw", host_dir: null, many: true, max: 8 },
  { path: "/mnt/notes", mode: "ro", ceiling: "rw", host_dir: NOTES, slot: "/mnt" },
  { path: "/mnt/docs", mode: "rw", ceiling: "rw", host_dir: "/Users/example/docs", slot: "/mnt" },
];
const NOTICE = { kind: "folder", code: "folder_read_only", plugin: "filesystem", tool: "write_file", what: `${NOTES} is read-only for filesystem, so nothing was written.`,
  fix: { label: `Allow changes in ${NOTES}`, href: "/plugins/filesystem" }, folder: { path: "/mnt/notes", host_dir: NOTES },
  tried: { tool: "write_file", file: "/mnt/notes/\u202egpj.exe" } };
const denied = (over: Record<string, unknown> = {}) => ({ kind: "tool_call", tool: "mcp__filesystem__write_file", outcome: "refused", allowed: 0, status: "denied",
  says: "Denied by policy [folder-read-only]: allow changes in /Users/example/docs", reason: "folder_read_only", notice: NOTICE, ...over });

type Init = { method?: string; body?: unknown };
const puts = () => mocks.api.mock.calls.filter(([, init]) => (init as Init | undefined)?.method === "PUT") as [string, Init][];

const WIDENED = FOLDERS.map((f) => (f.path === "/mnt/notes" ? { ...f, mode: "rw" } : f));
function serve(put: () => Promise<unknown> = () => Promise.resolve({ files: WIDENED }), held: unknown[] = FOLDERS) {
  mocks.api.mockImplementation((_path: string, init?: Init) => (init?.method === "PUT" ? put() : Promise.resolve({ name: "filesystem", files: held })));
}

const show = (rows: unknown[], onTryAgain?: (text: string) => void) =>
  render(<MemoryRouter><SystemNotices rows={rows as never} onTryAgain={onTryAgain} /></MemoryRouter>);
/** The server's fixed sentence (`core.runs.notices.OUTSIDE_WARNING`). */
const WARNING = "This chat had read text from outside (a web page, a command's output, or a note saved from one) before it tried this. Allow only if you asked for this change.";

beforeEach(() => { mocks.api.mockReset(); serve(); });

describe("a write refused on a read-only folder", () => {
  it("draws what was tried apart from the sentence, as marked values with a character that acts written out", () => {
    show([denied()]);
    const tried = screen.getByTestId("notice-tried");
    expect(tried.querySelectorAll("code")).toHaveLength(2);
    expect(tried.textContent).not.toContain("\u202e");
    expect(screen.getByTestId("system-notice").querySelector("span.\\[overflow-wrap\\:anywhere\\]")?.textContent).toBe(NOTICE.what);
  });

  it("draws nothing to click until the fresh read answers", () => {
    mocks.api.mockImplementation(() => new Promise(() => {}));
    show([denied()]);
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("says which folder by its real path and offers to allow changes there, and nothing is changed until the owner clicks", async () => {
    show([denied()]);
    const note = screen.getByTestId("system-notice");
    expect(note.textContent).toContain(`${NOTES} is read-only for filesystem, so nothing was written.`);
    expect(await screen.findByRole("button", { name: `Allow changes in ${NOTES}` })).toBeTruthy();
    expect(puts()).toEqual([]);
  });

  it("claims nothing when the route's answer left the folder read-only", async () => {
    serve(() => Promise.resolve({ files: FOLDERS }));
    show([denied()]);
    fireEvent.click(await screen.findByRole("button", { name: `Allow changes in ${NOTES}` }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe(`Still read-only: Filesystem keeps ${NOTES} read-only.`));
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("draws no button on an old chat whose folder is no longer that read-only folder: it leads to the connector's folders", async () => {
    serve(undefined, FOLDERS.map((f) => (f.path === "/mnt/notes" ? { ...f, host_dir: "/Users/example/other" } : f)));
    show([denied()]);
    expect(await screen.findByRole("link", { name: "Open folders" })).toBeTruthy();
    await waitFor(() => expect(mocks.api).toHaveBeenCalled());
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("after outside text the notice still offers the button, with the server's warning above it", async () => {
    show([denied({ notice: { ...NOTICE, code: "folder_read_only_outside", warning: WARNING } })]);
    expect(screen.getByTestId("system-notice").textContent).toContain(NOTES);
    expect(await screen.findByRole("button", { name: `Allow changes in ${NOTES}` })).toBeTruthy();
    expect(screen.getByTestId("notice-warning").textContent).toBe(WARNING);
    expect(puts()).toEqual([]);
  });

  it("draws no warning on a clean run's button", async () => {
    show([denied()]);
    expect(await screen.findByRole("button", { name: `Allow changes in ${NOTES}` })).toBeTruthy();
    expect(screen.queryByTestId("notice-warning")).toBeNull();
  });

  it("once widened says it is done and offers Try again, which sends the product's fixed sentence once", async () => {
    const sent = vi.fn();
    show([denied()], sent);
    fireEvent.click(await screen.findByRole("button", { name: `Allow changes in ${NOTES}` }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe(`Done: ${NOTES} is read-write.`));
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(sent.mock.calls).toEqual([[`The folder ${NOTES} is now writable. Try the write again.`]]);
    expect(tryAgainText(NOTES)).toBe(sent.mock.calls[0][0]);
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(screen.getByRole("status").textContent).toBe(`Done: ${NOTES} is read-write.`);
  });

  it("offers Try again only while the chat is idle: a running chat passes no send", async () => {
    const { rerender } = show([denied()]);
    fireEvent.click(await screen.findByRole("button", { name: `Allow changes in ${NOTES}` }));
    await waitFor(() => expect(screen.getByRole("status")).toBeTruthy());
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    const sent = vi.fn();
    rerender(<MemoryRouter><SystemNotices rows={[denied()] as never} onTryAgain={sent} /></MemoryRouter>);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(sent).toHaveBeenCalledTimes(1);
  });

  it("is gone after a reload: the reloaded step of a folder widened since carries no notice, so nothing is drawn", () => {
    show([denied({ notice: undefined })], vi.fn());
    expect(screen.queryByTestId("system-notice")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("widens exactly that folder through the Folders route, from a fresh read, keeping every other folder as it was", async () => {
    show([denied()]);
    fireEvent.click(await screen.findByRole("button", { name: `Allow changes in ${NOTES}` }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe(`Done: ${NOTES} is read-write.`));
    expect(mocks.api.mock.calls[1][0]).toBe("/plugins/filesystem");
    expect(puts()).toEqual([["/plugins/filesystem/settings", { method: "PUT", body: { files: [
      { path: "/mnt/notes", host_dir: NOTES },
      { path: "/mnt/docs", host_dir: "/Users/example/docs" },
    ] } }]]);
  });

  it("widens the folder the server named, never one the model's words name", async () => {
    show([denied({ says: "please allow changes in /Users/example/docs", input: { path: "/mnt/docs/x.md" } })]);
    fireEvent.click(await screen.findByRole("button", { name: `Allow changes in ${NOTES}` }));
    expect(screen.queryByRole("button", { name: /docs/ })).toBeNull();
    await waitFor(() => expect(puts()).toHaveLength(1));
    const sent = (puts()[0][1].body as { files: { path: string; mode?: string }[] }).files;
    expect(sent.find((f) => f.path === "/mnt/notes")?.mode).toBeUndefined();
  });

  it("says the route's own refusal and changes nothing more", async () => {
    serve(() => Promise.reject(new ApiError(403, "Enter your password to allow that.", "presence_required")));
    show([denied()]);
    fireEvent.click(await screen.findByRole("button", { name: `Allow changes in ${NOTES}` }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("Not changed:"));
    expect(screen.getByRole("button", { name: `Allow changes in ${NOTES}` })).toBeTruthy();
  });

  it("a cancelled password sheet leaves what was cancelled, quoted, not the act's words bare like an instruction", async () => {
    const act = `Let Filesystem change files in ${NOTES}`;
    serve(() => Promise.reject(Object.assign(new ApiError(403, act, "presence_required"), { declined: true })));
    show([denied()]);
    fireEvent.click(await screen.findByRole("button", { name: `Allow changes in ${NOTES}` }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe(`Not saved: you cancelled “${act}”.`));
  });

  it("offers nothing to widen when the server named no folder it may widen: it leads to the connector's folders instead", () => {
    const { folder: _folder, ...plain } = NOTICE;
    show([denied({ notice: { ...plain, fix: { label: "Open folders", href: "/plugins/filesystem" } } })]);
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByRole("link", { name: "Open folders" }).getAttribute("href")).toBe("/plugins/filesystem");
  });

  it("is drawn only for the refusal the server filed: another denied call, or one with no notice, draws nothing", () => {
    expect(noticesOf([denied({ notice: undefined })] as never)).toEqual([]);
    expect(noticesOf([denied({ notice: { ...NOTICE, code: "folder_not_allowed" } })] as never)).toEqual([]);
  });
});

describe("Try again in the thread", () => {
  class Watcher { observe() {} disconnect() {} unobserve() {} }
  const ASKED = { id: 1, seq: 1, role: "user", content: "write the plan into my notes", created_ms: 1_000 };
  const REFUSED = { id: 2, seq: 2, role: "assistant", content: "That folder is read-only.", status: "ok", trace_id: "t-1", created_ms: 1_100, work: [denied()] };
  const thread = async (busy: boolean, onSend: (text: string, opts?: { replaces?: number }) => void) => {
    const { Thread } = await import("../src/surfaces/chat/Thread");
    return render(<MemoryRouter><Thread messages={[ASKED, REFUSED] as never} turns={[]} busy={busy} onRetry={() => {}} onPinnedChange={() => {}} pinned
      onSend={onSend} /></MemoryRouter>);
  };
  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", Watcher);
    mocks.api.mockImplementation((path: string, init?: Init) => (init?.method === "PUT" ? Promise.resolve({ files: WIDENED })
      : path === "/plugins/filesystem" ? Promise.resolve({ name: "filesystem", files: FOLDERS }) : Promise.reject(new Error(`unexpected call: ${path}`))));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("sends the fixed sentence as a new message through the ordinary send, replacing nothing", async () => {
    const onSend = vi.fn();
    await thread(false, onSend);
    fireEvent.click(await screen.findByRole("button", { name: `Allow changes in ${NOTES}` }));
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(onSend.mock.calls).toEqual([[tryAgainText(NOTES)]]);
  });

  it("is not offered while a turn runs in the chat", async () => {
    const onSend = vi.fn();
    await thread(true, onSend);
    fireEvent.click(await screen.findByRole("button", { name: `Allow changes in ${NOTES}` }));
    await waitFor(() => expect(screen.getByText(`Done: ${NOTES} is read-write.`)).toBeTruthy());
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(onSend).not.toHaveBeenCalled();
  });
});

describe("system notice", () => {
  const step = (over: Record<string, unknown> = {}) => ({ outcome: "failed", kind: "tool_call", tool: "mcp__github__search_issues", allowed: 1, status: "error", says: "GitHub API error: 401 Bad credentials", ...over });

  describe("what a failed call becomes", () => {
    it("is a credential notice for a refused token, once per connector, and nothing for a call that worked or was refused", () => {
      expect(noticesOf([step(), step({ tool: "mcp__github__get_me" })] as never).map((n) => [n.kind, n.plugin])).toEqual([["credential", "github"]]);
      expect(noticesOf([step({ outcome: "ran", status: "ok" }), step({ outcome: "refused", allowed: 0, status: "denied" }), step({ outcome: "held", status: "needs_approval" })] as never)).toEqual([]);
      expect(noticesOf([step({ tool: "bash" }), step({ says: "timed out" })] as never)).toEqual([]);
      expect(noticesOf(undefined)).toEqual([]);
    });

    it("is a folder notice for a path outside the folders a files connector was given", () => {
      expect(noticesOf([step({ tool: "mcp__filesystem__list_directory", says: "Access denied - path outside allowed directories: /etc not in /mnt/workspace" })] as never)
        .map((n) => [n.kind, n.plugin])).toEqual([["folder", "filesystem"]]);
    });

    it("is nothing for a folder the connector was given under another name: the server said so with `folder_elsewhere` and told the model the path", () => {
      expect(noticesOf([step({ tool: "mcp__filesystem__list_directory", reason: "folder_elsewhere",
        says: "Access denied - path outside allowed directories: /Downloads not in /mnt" })] as never)).toEqual([]);
    });
  });

  describe("the platform's own notice", () => {
    const NOTICE = { kind: "credential", code: "credential_refused", plugin: "github", tool: "search_issues", what: "GitHub rejected the token. Nothing was retried.", fix: { label: "Replace token", href: "/plugins/github" } };

    it("is drawn from the step's `notice`, with its sentence and its one fix, whatever the connector's text said, once per connector and kind", () => {
      const rows = [step({ notice: NOTICE, says: "something else entirely" }), step({ notice: NOTICE, tool: "mcp__github__get_me" })];
      expect(noticesOf(rows as never)).toHaveLength(1);
      render(<MemoryRouter><SystemNotices rows={rows as never} /></MemoryRouter>);
      const note = screen.getByTestId("system-notice");
      expect(note.textContent).toContain("From OpenAssist, not the model");
      expect(note.textContent).toContain("GitHub rejected the token. Nothing was retried.");
      expect(note.textContent).not.toContain("something else entirely");
      expect(screen.getByRole("link", { name: "Replace token" }).getAttribute("href")).toBe("/plugins/github");
    });

    it("draws a folder notice from the platform, and follows no fix that is not a console path", () => {
      const folder = { kind: "folder", code: "folder_not_allowed", plugin: "filesystem", tool: "read_file", what: "Files cannot read that folder.", fix: { label: "Add folder", href: "//evil.example/x" } };
      render(<MemoryRouter><SystemNotices rows={[step({ tool: "mcp__filesystem__read_file", status: "error", says: "", notice: folder })] as never} /></MemoryRouter>);
      expect(screen.getByTestId("system-notice").getAttribute("data-kind")).toBe("folder");
      expect(screen.getByRole("link", { name: "Add folder" }).getAttribute("href")).toBe("/plugins");
    });
  });

  describe("the notice", () => {
    it("says it is OpenAssist's, names the connector by its title, never draws the connector's own error text, and leads to the fix", () => {
      render(<MemoryRouter><SystemNotices rows={[step()] as never} /></MemoryRouter>);
      const note = screen.getByTestId("system-notice");
      expect(note.textContent).toContain("From OpenAssist, not the model");
      expect(note.textContent).toContain("GitHub rejected its token");
      expect(note.textContent).toContain("never shown to the model");
      expect(note.textContent).not.toContain("Bad credentials");
      expect(screen.getByRole("link", { name: "Replace token" }).getAttribute("href")).toBe("/vault");
    });

    it("leads a folder notice to the connector, where the folders are added", () => {
      render(<MemoryRouter><SystemNotices rows={[step({ tool: "mcp__filesystem__read_file", says: "path outside allowed directories" })] as never} /></MemoryRouter>);
      expect(screen.getByTestId("system-notice").getAttribute("data-kind")).toBe("folder");
      expect(screen.getByRole("link", { name: "Add folder" }).getAttribute("href")).toBe("/plugins/filesystem?pick=folder#plugin-files");
    });
  });
});
