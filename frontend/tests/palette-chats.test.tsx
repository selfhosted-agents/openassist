/* ⌘K FINDS A CHAT BY ITS TITLE (or by what was said in it): the query is asked of the conversation list a moment after the last key, the chats
 * come after the pages and verbs, Enter or a click opens the one chosen, and a search that fails says so rather than "nothing". */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { CommandProvider, useCommandSource } from "../src/kernel/shell/commands";
import PaletteSheet from "../src/kernel/shell/PaletteSheet";

const Where = () => { const at = useLocation(); return <p data-testid="where">{at.pathname + at.hash}</p>; };
function Pages() {
  useCommandSource(() => [{ id: "go:tasks", title: "Tasks", group: "Chat", hint: "what runs on a schedule", run: () => undefined }], []);
  return null;
}
const sheet = () => render(
  <MemoryRouter initialEntries={["/today"]}>
    <CommandProvider><Pages /><PaletteSheet onClose={() => undefined} /></CommandProvider>
    <Routes><Route path="*" element={<Where />} /></Routes>
  </MemoryRouter>);
const box = () => screen.getByRole("textbox", { name: "search and run" });

beforeEach(() => {
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => Promise.resolve(path.includes("q=backup")
    ? [{ id: "s1", title: "Fix backup retention", snippet: "Step 2 of 4 is running.", updated_ms: Date.now() },
       { id: "s2", title: "Untitled thing", snippet: "The last answer.", match: "…the nightly backup of the media volume…", updated_ms: Date.now() }] : []));
});

describe("chats in the palette", () => {
  it("asks the list for what was typed and offers the chats it answers, after the pages", async () => {
    sheet();
    fireEvent.change(box(), { target: { value: "backup" } });
    expect(await screen.findByRole("option", { name: /Fix backup retention/ })).toBeTruthy();
    expect(mocks.api).toHaveBeenCalledWith("/sessions?spoken_in=true&overhead=false&limit=6&q=backup");
    expect(screen.getByRole("option", { name: /Step 2 of 4 is running\./ })).toBeTruthy();
    expect(screen.getByText("chats")).toBeTruthy();
  });

  it("quotes the words the search found when it found some, and the chat's last line when it did not", async () => {
    sheet();
    fireEvent.change(box(), { target: { value: "backup" } });
    await screen.findByRole("option", { name: /Fix backup retention/ });
    expect(screen.getByRole("option", { name: /the nightly backup of the media volume/ })).toBeTruthy();
    expect(screen.queryByRole("option", { name: /The last answer\./ })).toBeNull();
  });

  it("asks nothing for one letter, and the empty box lists the recent chats (m8)", async () => {
    mocks.api.mockImplementation((path: string) => Promise.resolve(path.includes("q=") ? []
      : [{ id: "s9", title: "Plan the railway", snippet: "Track first.", updated_ms: Date.now() }]));
    sheet();
    expect(await screen.findByRole("option", { name: /Plan the railway/ })).toBeTruthy();
    expect(screen.getByText("recent chats")).toBeTruthy();
    expect(mocks.api).toHaveBeenCalledWith("/sessions?spoken_in=true&overhead=false&limit=6");
    mocks.api.mockClear();
    fireEvent.change(box(), { target: { value: "b" } });
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(mocks.api).not.toHaveBeenCalled();
    expect(screen.queryByText(/chats/)).toBeNull();
  });

  it("opens the chat Enter lands on", async () => {
    sheet();
    fireEvent.change(box(), { target: { value: "backup" } });
    await screen.findByRole("option", { name: /Fix backup retention/ });
    fireEvent.keyDown(box(), { key: "Enter" });
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/chat/s1"));
  });

  it("opens a chat by a click", async () => {
    sheet();
    fireEvent.change(box(), { target: { value: "backup" } });
    fireEvent.click(await screen.findByRole("button", { name: /Untitled thing/ }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/chat/s2"));
  });

  it("does not leave the last query's chats under the next one", async () => {
    sheet();
    fireEvent.change(box(), { target: { value: "backup" } });
    await screen.findByRole("option", { name: /Fix backup retention/ });
    fireEvent.change(box(), { target: { value: "backups" } });
    await waitFor(() => expect(screen.queryByRole("option", { name: /Fix backup retention/ })).toBeNull());
  });

  it("says a search that failed, and still lists the pages", async () => {
    mocks.api.mockImplementation(() => Promise.reject(new Error("down")));
    sheet();
    fireEvent.change(box(), { target: { value: "tasks" } });
    await screen.findByText("The chats could not be searched just now.");
    expect(screen.getByRole("option", { name: /Tasks/ })).toBeTruthy();
  });
});

describe("the pages the prototype's palette lists", () => {
  async function shellRows(query: string) {
    const { ShellCommands } = await import("../src/kernel/shell/ShellCommands");
    const { TurnProvider } = await import("../src/kernel/lib/TurnStore");
    const view = render(
      <MemoryRouter initialEntries={["/today"]}>
        <TurnProvider><CommandProvider><ShellCommands /><PaletteSheet onClose={() => undefined} /></CommandProvider></TurnProvider>
        <Routes><Route path="*" element={<Where />} /></Routes>
      </MemoryRouter>);
    fireEvent.change(box(), { target: { value: query } });
    return view;
  }

  it.each([
    ["add a connector", "/plugins/marketplace"], ["under the hood", "/advanced"], ["more settings", "/settings/privacy"], ["new space", "/spaces/new"], ["marketplace", "/plugins/marketplace"],
    ["usage", "/activity/usage"], ["analyst", "/activity/analyst"], ["audit", "/activity/audit"], ["agents", "/advanced/agents"], ["vault audit", "/activity/keys"], ["how it works", "/security"],
  ])("%s opens %s", async (query, to) => {
    await shellRows(query);
    fireEvent.keyDown(box(), { key: "Enter" });
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe(to));
  });

  it.each([
    ["export", "/settings/data#export"], ["backup", "/settings/data#backup"], ["password", "/settings/security#password"],
    ["sign out", "/settings/general#signout"], ["timezone", "/settings/general#timezone"], ["privacy and asking", "/settings/privacy"],
    ["use from other apps", "/settings/apps"], ["notifications", "/settings/notifications"],
  ])("finds the Settings place %s by name and opens %s", async (query, to) => {
    await shellRows(query);
    fireEvent.keyDown(box(), { key: "Enter" });
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe(to));
  });

  it("opens on New chat and the rail's pages, and offers a setting or a verb only once typed (m8)", async () => {
    await shellRows("");
    const names = screen.getAllByRole("option").map((row) => row.textContent ?? "");
    expect(names[0]).toMatch(/^New chat/);
    expect(names.some((name) => /^Today/.test(name))).toBe(true);
    expect(names.some((name) => /in Settings|^Theme|^Run setup again/.test(name)), "no settings or verbs on the empty box").toBe(false);
    fireEvent.keyDown(box(), { key: "Enter" });
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/chat/new"));
  });

  it("says what Stop everything running can reach when nothing is replying here: the tray also counts runs from tasks, which it does not stop", async () => {
    await shellRows("stop everything");
    expect(await screen.findByText(/No chat reply is running in this window, so there is nothing here to stop\. Runs from tasks are in the tray/)).toBeTruthy();
    expect(document.body.textContent).not.toContain("Nothing is running");
  });
});
