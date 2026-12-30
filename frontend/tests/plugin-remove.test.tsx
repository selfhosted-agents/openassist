/* Remove on a plugin's page. The button opens a panel that reads `GET /plugins/{name}/removal` and prints exactly what goes and what
 * stays, whole; nothing is written until the owner taps Remove inside it, and Cancel or Escape writes nothing. A removal that is
 * blocked says why and offers no Remove. The answer's `left`, the cleanup steps that did not happen, is told, and then the owner is
 * on Plugins. */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
/* The shell's revisions, which move when the event stream says a kind of thing changed; a test moves one by hand. */
const live = vi.hoisted(() => {
  const subs = new Set<() => void>();
  const revisions: Record<string, string> = {};
  return {
    subs, revisions,
    move: (kind: string) => { revisions[kind] = String(Number(revisions[kind] ?? 0) + 1); subs.forEach((notify) => notify()); },
  };
});

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

vi.mock("../src/kernel/lib/stream", async (real) => {
  const { useSyncExternalStore } = await import("react");
  return {
    ...(await real<Record<string, unknown>>()),
    useRevision: (kind: string) => useSyncExternalStore(
      (notify) => { live.subs.add(notify); return () => live.subs.delete(notify); }, () => live.revisions[kind] ?? ""),
  };
});

import { ApiError } from "../src/kernel/lib/api";
import Plugins from "../src/surfaces/plugins/Plugins";
import { deletes, FILESYSTEM, GOOGLE, REMOVAL, serve } from "./plugin-detail-world";

const removed = (left: unknown[] = []) => () =>
  Promise.resolve({ removed: true, name: "filesystem", goes: REMOVAL.goes, stays: REMOVAL.stays, left });
const reads = () => mocks.api.mock.calls.filter(([path]) => String(path).endsWith("/removal"));

function open() {
  return render(
    <MemoryRouter initialEntries={["/plugins/filesystem"]}>
      <Routes><Route path="/plugins/*" element={<Plugins />} /></Routes>
      <Link to="/plugins/google-workspace">next connector</Link>
    </MemoryRouter>);
}

const opener = async () => {
  const button = await screen.findByRole("button", { name: /^Remove .+…$/ });
  expect(button.className, "the opener is red, as the prototype draws it (`btn danger`)").toMatch(/border-stop/);
  return button;
};
const ask = async () => {
  fireEvent.click(await opener());
  return await screen.findByRole("dialog", { name: "Remove Filesystem?" });
};
/** The panel once what removal does has been read into it. */
const asked = async () => {
  const group = await ask();
  await within(group).findByRole("list", { name: "goes" });
  return within(group);
};
const items = (list: HTMLElement) => within(list).getAllByRole("listitem").map((li) => li.textContent);

beforeEach(() => {
  mocks.api.mockReset();
  for (const kind of Object.keys(live.revisions)) delete live.revisions[kind];
});

describe("before the owner asks", () => {
  it("draws the button and nothing else: no panel, no read of the removal, nothing written", async () => {
    serve(mocks.api);
    open();
    await opener();
    expect(screen.queryByRole("dialog", { name: /^Remove / })).toBeNull();
    expect(reads()).toEqual([]);
    expect(deletes(mocks.api)).toEqual([]);
  });

  it("is not on a page that could not be read", async () => {
    serve(mocks.api, FILESYSTEM, { detail: () => Promise.reject(new ApiError(503, "the connector store is not readable")) });
    open();
    await screen.findByText("Could not read this connector: the connector store is not readable");
    expect(screen.queryByRole("button", { name: /^Remove .+…$/ })).toBeNull();
  });
});

describe("the sheet", () => {
  it("is the prototype's: the question with its one line, Goes and Stays side by side, Cancel and a red Remove", async () => {
    serve(mocks.api);
    open();
    const sheet = await screen.findByRole("button", { name: /^Remove .+…$/ }).then((b) => { fireEvent.click(b); return screen.findByRole("dialog", { name: "Remove Filesystem?" }); });
    expect(within(sheet).getByText("It stops at once. Chats that need it will say it's gone.")).toBeTruthy();
    await within(sheet).findByRole("list", { name: "goes" });
    expect(within(sheet).getAllByRole("button").map((b) => b.textContent)).toEqual(["Cancel", "Remove"]);
  });
});

describe("the panel", () => {
  it("reads what removing this connector does, from the connector's own removal route", async () => {
    serve(mocks.api);
    open();
    await asked();
    expect(reads().map(([path]) => path)).toEqual(["/plugins/filesystem/removal"]);
  });

  it("prints every line of what goes and what stays, as the server wrote it", async () => {
    serve(mocks.api);
    open();
    const panel = await asked();
    expect(items(panel.getByRole("list", { name: "goes" }))).toEqual(REMOVAL.goes.map((l) => l.says));
    expect(items(panel.getByRole("list", { name: "stays" }))).toEqual(REMOVAL.stays.map((l) => l.says));
  });

  it("prints a long sentence and a long list whole: nothing cut, folded or scrolled away", async () => {
    const long = (i: number) => `Removes its skill triage-${i}, which is read by the model when it is asked to sort ${"a very long list of messages ".repeat(8)}end ${i}.`;
    const goes = Array.from({ length: 30 }, (_, i) => ({ kind: "skill", name: `triage-${i}`, says: long(i) }));
    const stays = Array.from({ length: 12 }, (_, i) => ({ kind: "folder", name: `/f/${i}`, says: `Your folder /Users/example/${"nested/".repeat(20)}${i} is not touched.` }));
    serve(mocks.api, FILESYSTEM, { removal: () => Promise.resolve({ ...REMOVAL, goes, stays }) });
    open();
    const panel = await asked();
    expect(items(panel.getByRole("list", { name: "goes" }))).toEqual(goes.map((l) => l.says));
    expect(items(panel.getByRole("list", { name: "stays" }))).toEqual(stays.map((l) => l.says));
    const markup = screen.getByRole("dialog", { name: "Remove Filesystem?" });
    expect(markup.textContent).not.toContain("…");
    expect(markup.querySelectorAll(".truncate, [class*='line-clamp'], [class*='max-h-'], [class*='overflow-hidden'], details").length).toBe(0);
  });

  it("offers neither Remove nor the lists while the read is out, and Cancel still closes it", async () => {
    serve(mocks.api, FILESYSTEM, { removal: () => new Promise(() => {}) });
    open();
    const group = await ask();
    await waitFor(() => expect(group.querySelectorAll(".skeleton").length).toBeGreaterThan(0));
    expect(within(group).queryByRole("button", { name: "Remove" })).toBeNull();
    expect(within(group).queryByRole("list")).toBeNull();
    fireEvent.click(within(group).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog", { name: "Remove Filesystem?" })).toBeNull();
  });

  it("says why it could not read it, with a Retry, and offers no Remove", async () => {
    let down = true;
    serve(mocks.api, FILESYSTEM, {
      removal: () => (down ? Promise.reject(new ApiError(503, "the rooms broker does not answer, so nothing was removed.")) : Promise.resolve(structuredClone(REMOVAL))),
    });
    open();
    const group = within(await ask());
    expect(await group.findByText("Could not read what removing it does: the rooms broker does not answer, so nothing was removed.")).toBeTruthy();
    expect(group.queryByRole("button", { name: "Remove" })).toBeNull();
    down = false;
    fireEvent.click(group.getByRole("button", { name: "Retry" }));
    expect(await group.findByRole("button", { name: "Remove" })).toBeTruthy();
    expect(group.queryByText(/Could not read/)).toBeNull();
  });

  it("reads again each time it is opened, so a call that began since is not missed", async () => {
    serve(mocks.api);
    open();
    const first = await asked();
    fireEvent.click(first.getByRole("button", { name: "Cancel" }));
    await asked();
    expect(reads().length).toBe(2);
  });
});

describe("a removal that is blocked", () => {
  const blocked = { code: "call_running", says: "A call of filesystem is running. Remove it when the call has finished." };

  it("says why, offers no Remove, and writes nothing", async () => {
    serve(mocks.api, FILESYSTEM, { removal: () => Promise.resolve({ ...REMOVAL, blocked }) });
    open();
    const group = within(await ask());
    expect(await group.findByText(blocked.says)).toBeTruthy();
    expect(group.queryByRole("button", { name: "Remove" })).toBeNull();
    expect(group.getByRole("button", { name: "Cancel" })).toBeTruthy();
    expect(deletes(mocks.api)).toEqual([]);
  });

  it("can be asked again, and offers Remove once nothing is running", async () => {
    let running = true;
    serve(mocks.api, FILESYSTEM, { removal: () => Promise.resolve({ ...REMOVAL, blocked: running ? blocked : null }) });
    open();
    const group = within(await ask());
    await group.findByText(blocked.says);
    running = false;
    fireEvent.click(group.getByRole("button", { name: "Check again" }));
    expect(await group.findByRole("button", { name: "Remove" })).toBeTruthy();
    expect(group.queryByText(blocked.says)).toBeNull();
  });
});

describe("Remove is a second tap", () => {
  it("writes nothing on opening, nothing on Cancel, and one DELETE of this connector on Remove", async () => {
    serve(mocks.api);
    open();
    const panel = await asked();
    expect(deletes(mocks.api)).toEqual([]);
    fireEvent.click(panel.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog", { name: "Remove Filesystem?" })).toBeNull();
    expect(deletes(mocks.api)).toEqual([]);

    const again = await asked();
    fireEvent.click(again.getByRole("button", { name: "Remove" }));
    await screen.findByRole("heading", { level: 1, name: "Connectors" });
    expect(deletes(mocks.api).map(([path, init]) => [path, (init as { method: string }).method])).toEqual([["/plugins/filesystem", "DELETE"]]);
  });

  it("takes the owner to Connectors when every step of the cleanup happened", async () => {
    serve(mocks.api, FILESYSTEM, { remove: removed([]) });
    open();
    fireEvent.click((await asked()).getByRole("button", { name: "Remove" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Connectors" })).toBeTruthy();
    expect(screen.queryByText(/did not happen/)).toBeNull();
    expect((await screen.findByTestId("removed-toast")).textContent).toBe("Removed Filesystem.");
  });

  it("is busy while the DELETE is out: a second tap sends no second one, and Escape does not pretend to cancel it", async () => {
    serve(mocks.api, FILESYSTEM, { remove: () => new Promise(() => {}) });
    open();
    const panel = await asked();
    const confirm = panel.getByRole("button", { name: "Remove" });
    fireEvent.click(confirm);
    await waitFor(() => expect(confirm.getAttribute("aria-busy")).toBe("true"));
    fireEvent.click(confirm);
    fireEvent.keyDown(confirm, { key: "Escape" });
    expect(deletes(mocks.api).length).toBe(1);
    expect(screen.getByRole("dialog", { name: "Remove Filesystem?" })).toBeTruthy();
  });

  it("says the sentence of a refusal and leaves the connector where it was, with Remove still on offer", async () => {
    serve(mocks.api, FILESYSTEM, {
      remove: () => Promise.reject(new ApiError(409, "A call of filesystem is running. Remove it when the call has finished.")),
    });
    open();
    const panel = await asked();
    fireEvent.click(panel.getByRole("button", { name: "Remove" }));
    expect(await panel.findByText("Not removed: A call of filesystem is running. Remove it when the call has finished.")).toBeTruthy();
    // The sheet is modal, so the page behind it is hidden from the accessibility tree while it is open.
    expect(screen.getByRole("heading", { level: 1, name: "Filesystem", hidden: true })).toBeTruthy();
    expect(screen.queryByRole("heading", { level: 1, name: "Connectors", hidden: true })).toBeNull();
    expect(panel.getByRole("button", { name: "Remove" })).toHaveProperty("disabled", false);
  });
});

describe("what was left", () => {
  const LEFT = [
    { step: "image", says: "Its image was not deleted: the engine did not answer." },
    { step: "grant", says: "Its Google sign-in was not withdrawn: hostd did not answer." },
  ];

  it("tells each step that did not happen, in the server's words, before the owner leaves", async () => {
    serve(mocks.api, FILESYSTEM, { remove: removed(LEFT) });
    open();
    fireEvent.click((await asked()).getByRole("button", { name: "Remove" }));
    const group = within(await screen.findByRole("group", { name: "Removed Filesystem" }));
    expect(group.getByText(/did not happen/)).toBeTruthy();
    const steps = group.getByRole("list", { name: "left" });
    expect(items(steps)).toEqual(["image: Its image was not deleted: the engine did not answer.", "grant: Its Google sign-in was not withdrawn: hostd did not answer."]);
    expect(screen.queryByRole("heading", { level: 1, name: "Connectors" })).toBeNull();
  });

  it("goes to Connectors from there, and stays put until then", async () => {
    serve(mocks.api, FILESYSTEM, { remove: removed(LEFT) });
    open();
    fireEvent.click((await asked()).getByRole("button", { name: "Remove" }));
    const group = within(await screen.findByRole("group", { name: "Removed Filesystem" }));
    expect(group.getByRole("link", { name: "Go to Connectors" }).getAttribute("href")).toBe("/plugins");
    fireEvent.click(group.getByRole("link", { name: "Go to Connectors" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Connectors" })).toBeTruthy();
  });

  it("holds when the page is read again and the connector is no longer there", async () => {
    let gone = false;
    serve(mocks.api, FILESYSTEM, {
      remove: () => { gone = true; return removed(LEFT)(); },
      detail: () => (gone ? Promise.reject(new ApiError(404, "No connector by that name.")) : Promise.resolve(structuredClone(FILESYSTEM))),
    });
    open();
    fireEvent.click((await asked()).getByRole("button", { name: "Remove" }));
    await screen.findByRole("group", { name: "Removed Filesystem" });
    const readsOfIt = () => mocks.api.mock.calls.filter(([path, init]) => path === "/plugins/filesystem" && !init).length;
    const before = readsOfIt();
    act(() => live.move("approvals"));
    await waitFor(() => expect(readsOfIt()).toBeGreaterThan(before));
    await new Promise((done) => setTimeout(done, 20));
    expect(screen.getByRole("group", { name: "Removed Filesystem" })).toBeTruthy();
    expect(screen.queryByText("No connector by that name.")).toBeNull();
  });
});

describe("another connector's address", () => {
  /** The world, with a second plugin at its own address: a move from one to the other does not leave the route. */
  function twoPlugins(remove?: () => Promise<unknown>) {
    serve(mocks.api, FILESYSTEM, remove ? { remove } : {});
    const wired = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) =>
      (path === "/plugins/google-workspace" ? Promise.resolve(structuredClone(GOOGLE)) : wired(path, init)));
  }

  it("starts with no Removed card of the last connector's", async () => {
    twoPlugins(removed([{ step: "image", says: "Its image was not deleted: the engine did not answer." }]));
    open();
    fireEvent.click((await asked()).getByRole("button", { name: "Remove" }));
    await screen.findByRole("group", { name: "Removed Filesystem" });
    fireEvent.click(screen.getByRole("link", { name: "next connector", hidden: true }));
    expect(await screen.findByRole("heading", { level: 1, name: "Google Workspace" })).toBeTruthy();
    expect(await screen.findByRole("button", { name: /^Remove .+…$/ })).toBeTruthy();
    expect(screen.queryByRole("group", { name: /^Removed / })).toBeNull();
    expect(screen.queryByText(/did not happen/)).toBeNull();
  });

  it("starts with the Remove panel shut", async () => {
    twoPlugins();
    open();
    await asked();
    fireEvent.click(screen.getByRole("link", { name: "next connector", hidden: true }));
    expect(await screen.findByRole("heading", { level: 1, name: "Google Workspace" })).toBeTruthy();
    expect(await screen.findByRole("button", { name: /^Remove .+…$/ })).toBeTruthy();
    expect(screen.queryByRole("dialog", { name: /^Remove / })).toBeNull();
  });
});

describe("Escape", () => {
  it("closes the panel and writes nothing, and the hand is back on Remove…", async () => {
    serve(mocks.api);
    open();
    const panel = await asked();
    fireEvent.keyDown(panel.getByRole("button", { name: "Cancel" }), { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Remove Filesystem?" })).toBeNull();
    expect(deletes(mocks.api)).toEqual([]);
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: /^Remove .+…$/ })));
  });

  it("lands the hand on Cancel, the safe answer, and closes from there", async () => {
    serve(mocks.api);
    open();
    const group = await ask();
    const keep = within(group).getByRole("button", { name: "Cancel" });
    expect(document.activeElement).toBe(keep);
    fireEvent.keyDown(keep, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Remove Filesystem?" })).toBeNull();
    expect(deletes(mocks.api)).toEqual([]);
  });

  it("closes it while the read is still out", async () => {
    serve(mocks.api, FILESYSTEM, { removal: () => new Promise(() => {}) });
    open();
    const group = await ask();
    fireEvent.keyDown(within(group).getByRole("button", { name: "Cancel" }), { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Remove Filesystem?" })).toBeNull();
    expect(deletes(mocks.api)).toEqual([]);
  });
});

describe("both themes", () => {
  for (const theme of ["light", "dark"]) {
    it(`says what it means in words in ${theme}: the hue is never alone`, async () => {
      document.documentElement.dataset.theme = theme;
      try {
        serve(mocks.api, FILESYSTEM, { remove: removed([{ step: "image", says: "Its image was not deleted: the engine did not answer." }]) });
        open();
        const panel = await asked();
        expect(panel.getByText("Goes")).toBeTruthy();
        expect(panel.getByText("Stays")).toBeTruthy();
        fireEvent.click(panel.getByRole("button", { name: "Remove" }));
        const group = within(await screen.findByRole("group", { name: "Removed Filesystem" }));
        expect(group.getByText(/did not happen/)).toBeTruthy();
        const painted = Array.from(document.querySelectorAll<HTMLElement>("[style]")).map((el) => el.getAttribute("style") ?? "");
        expect(painted.filter((s) => /color|background|shadow|#[0-9a-f]{3,8}/i.test(s))).toEqual([]);
      } finally {
        delete document.documentElement.dataset.theme;
      }
    });
  }
});
