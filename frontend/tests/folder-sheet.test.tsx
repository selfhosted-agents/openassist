/* The folder browse sheet (`GET /folders?path=`): the owner walks the folders the broker offers, one level at a time, and takes the one it is in.
 * The broker names only folders a plugin may be given, so the sheet draws what it was told and judges none of it; the start can be walked and
 * never taken; a refusal or a failure is said in the server's words and the typed field still works. Driven through the install card's field and
 * the plugin page's editor, with a fake host behind the mocked client. Synthetic paths. */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { ApiError } from "../src/kernel/lib/api";
import { emptyPicks, FolderInput, type Picks } from "../src/surfaces/plugins/FolderInput";
import Plugins from "../src/surfaces/plugins/Plugins";
import { card } from "./fixtures/plugincard";
import { FILESYSTEM, serve } from "./plugin-detail-world";

const ROOT = "/Users/example";
const HOST: Record<string, string[]> = {
  [ROOT]: ["Documents", "Downloads", "code"],
  [`${ROOT}/Documents`]: ["Notes", "Receipts"],
  [`${ROOT}/Documents/Notes`]: [],
  [`${ROOT}/code`]: Array.from({ length: 3 }, (_, i) => `repo-${i}`),
};
const listing = (path: string, over: object = {}) => ({ path, root: ROOT, folders: HOST[path], truncated: false, pickable: path !== ROOT, home: true, ...over });

/** The fake host: `GET /folders` answers a path it holds, 400s one the broker would refuse and 502s when told to. */
function host(over: { refuse?: string[]; down?: boolean; truncated?: boolean } = {}) {
  mocks.api.mockImplementation((path: string) => {
    if (!path.startsWith("/folders")) return Promise.resolve({});
    const asked = decodeURIComponent(path.split("?path=")[1] ?? ROOT);
    if (over.down) return Promise.reject(new ApiError(502, "the rooms broker could not be reached", "folders_unavailable"));
    if (over.refuse?.includes(asked) || !(asked in HOST)) {
      return Promise.reject(new ApiError(400, `'${asked}' is at or under /etc, which the kernel or the system keeps and no room is given`, "mount_system"));
    }
    return Promise.resolve(listing(asked, { truncated: over.truncated ?? false }));
  });
}
const asked = () => mocks.api.mock.calls.map(([path]) => path as string).filter((p) => p.startsWith("/folders"));

beforeEach(() => {
  mocks.api.mockReset();
});

function Field_({ dir = "" }: { dir?: string }) {
  const c = card({ name: "notes", files: [{ path: "/data", mode: "rw", host_dir: null }] });
  const [picks, setPicks] = useState<Picks>({ ...emptyPicks(c), "/data": { dir, mode: "ro" } });
  return <FolderInput files={c.files} picks={picks} plugin="notes" readOnly={false} onPick={(path, pick) => setPicks((p) => ({ ...p, [path]: pick }))} />;
}
const sheet = async () => within(await screen.findByRole("dialog", { name: "Pick a folder" }));
const browse = () => fireEvent.click(screen.getByRole("button", { name: "Browse for /data" }));
const field = () => screen.getByRole("textbox", { name: "Folder for /data" }) as HTMLInputElement;

describe("the sheet on the install card's folder field", () => {
  it("opens at the start, lists names only, and says whose folder it is and that nothing above it is seen", async () => {
    host();
    render(<Field_ />);
    browse();
    const s = await sheet();
    expect((await s.findAllByRole("button")).map((b) => b.textContent)).toEqual(expect.arrayContaining(["~", "Documents", "Downloads", "code"]));
    expect(within(await s.findByRole("list", { name: "folders" })).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Documents", "Downloads", "code"]);
    expect(screen.getByText("Notes sees this folder and nothing above it.")).toBeTruthy();
    expect(asked()).toEqual(["/folders"]);
  });

  it("walks into a folder, shows where it is, goes back up by a crumb, and will not take the start", async () => {
    host();
    render(<Field_ />);
    browse();
    const s = await sheet();
    const use = () => s.getByRole("button", { name: "Use this folder" }) as HTMLButtonElement;
    await s.findByRole("list", { name: "folders" });
    expect(use().disabled).toBe(true);
    expect(s.getByText(/open a folder inside it to pick one/)).toBeTruthy();

    fireEvent.click(s.getByRole("button", { name: "Documents" }));
    await waitFor(() => expect(s.getByText("~/Documents")).toBeTruthy());
    expect(within(s.getByRole("navigation", { name: "folder path" })).getAllByRole("button").map((b) => b.textContent)).toEqual(["~", "Documents"]);
    expect(use().disabled).toBe(false);
    expect(asked()).toEqual(["/folders", `/folders?path=${encodeURIComponent(`${ROOT}/Documents`)}`]);

    fireEvent.click(within(s.getByRole("navigation", { name: "folder path" })).getByRole("button", { name: "~" }));
    await s.findByRole("button", { name: "Downloads" });
    expect(use().disabled).toBe(true);
  });

  it("fills the field with the folder it was in when it is taken, and closes", async () => {
    host();
    render(<Field_ />);
    browse();
    const s = await sheet();
    fireEvent.click(await s.findByRole("button", { name: "Documents" }));
    fireEvent.click(await s.findByRole("button", { name: "Notes" }));
    await waitFor(() => expect(s.getByText("~/Documents/Notes")).toBeTruthy());
    expect(s.getByText("No folders inside.")).toBeTruthy();
    fireEvent.click(s.getByRole("button", { name: "Use this folder" }));
    expect(field().value).toBe(`${ROOT}/Documents/Notes`);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("on Linux, where no home is named, draws the start as it is and walks through a home without taking it", async () => {
    const LINUX: Record<string, { folders: string[]; pickable: boolean }> = {
      "/home": { folders: ["alice"], pickable: false }, "/home/alice": { folders: ["code", "Documents"], pickable: false }, "/home/alice/code": { folders: [], pickable: true },
    };
    mocks.api.mockImplementation((path: string) => {
      const asked = decodeURIComponent(path.split("?path=")[1] ?? "/home");
      return Promise.resolve({ path: asked, root: "/home", home: false, truncated: false, ...LINUX[asked]! });
    });
    render(<Field_ />);
    browse();
    const s = await sheet();
    const use = () => s.getByRole("button", { name: "Use this folder" }) as HTMLButtonElement;
    fireEvent.click(await s.findByRole("button", { name: "alice" }));
    await waitFor(() => expect(s.getByText("/home/alice")).toBeTruthy());
    expect(within(s.getByRole("navigation", { name: "folder path" })).getAllByRole("button").map((b) => b.textContent)).toEqual(["/home", "alice"]);
    expect(use().disabled).toBe(true);
    expect(s.getByText(/open a folder inside it to pick one/)).toBeTruthy();
    fireEvent.click(s.getByRole("button", { name: "code" }));
    await waitFor(() => expect(use().disabled).toBe(false));
    fireEvent.click(use());
    expect(field().value).toBe("/home/alice/code");
  });

  it("opens at a path already typed, and ignores one that is not absolute", async () => {
    host();
    const typed = render(<Field_ dir={`${ROOT}/Documents`} />);
    browse();
    await sheet();
    await waitFor(() => expect(asked()).toEqual([`/folders?path=${encodeURIComponent(`${ROOT}/Documents`)}`]));
    typed.unmount();
    mocks.api.mockClear();
    render(<Field_ dir="notes" />);
    browse();
    await sheet();
    await waitFor(() => expect(asked()).toEqual(["/folders"]));
  });

  it("closes without picking when cancelled, and leaves what was typed", async () => {
    host();
    render(<Field_ dir="/typed/by/hand" />);
    mocks.api.mockClear();
    host();
    browse();
    const s = await sheet();
    fireEvent.click(s.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(field().value).toBe("/typed/by/hand");
  });

  it("says the broker's refusal of a typed place in its words and takes the owner back to the start", async () => {
    host({ refuse: ["/etc"] });
    render(<Field_ dir="/etc" />);
    browse();
    const s = await sheet();
    expect(await s.findByText(/Could not read that folder: '\/etc' is at or under \/etc/)).toBeTruthy();
    expect((s.getByRole("button", { name: "Use this folder" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(s.getByRole("button", { name: "Retry" }));
    await s.findByRole("button", { name: "Documents" });
    expect(asked().at(-1)).toBe("/folders");
  });

  it("says a broker that cannot be asked, offers no folder, and the typed field still works", async () => {
    host({ down: true });
    render(<Field_ />);
    browse();
    const s = await sheet();
    expect(await s.findByText(/the rooms broker could not be reached/)).toBeTruthy();
    expect(s.queryByRole("list", { name: "folders" })).toBeNull();
    const reads = asked().length;
    fireEvent.click(s.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(asked().length).toBe(reads + 1));
    fireEvent.click(s.getByRole("button", { name: "Cancel" }));
    fireEvent.change(field(), { target: { value: "/typed/by/hand" } });
    expect(field().value).toBe("/typed/by/hand");
  });

  it("says a list that was cut, and where to type the path instead", async () => {
    host({ truncated: true });
    render(<Field_ />);
    browse();
    const s = await sheet();
    expect(await s.findByText("Only the first folders are listed. Type the path instead.")).toBeTruthy();
  });

  it("is not on the field's tab order until asked for, and is a dialog with a name and a description", async () => {
    host();
    render(<Field_ />);
    expect(screen.queryByRole("dialog")).toBeNull();
    browse();
    const dialog = await screen.findByRole("dialog", { name: "Pick a folder" });
    expect(dialog.getAttribute("aria-describedby")).toBeTruthy();
  });
});

describe("the sheet on a connector's page", () => {
  it("fills the editor's field and saves what was picked", async () => {
    const world = serve(mocks.api, { ...FILESYSTEM, files: [{ path: "/data", mode: "ro", ceiling: "rw", host_dir: null }] } as never);
    const base = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) => (path.startsWith("/folders") ? host_(path) : base(path, init)));
    render(<MemoryRouter initialEntries={["/plugins/filesystem"]}><Routes><Route path="/plugins/*" element={<Plugins />} /></Routes></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Pick a folder… for /data" }));
    fireEvent.click(screen.getByRole("button", { name: "Browse for /data" }));
    const s = await sheet();
    fireEvent.click(await s.findByRole("button", { name: "Documents" }));
    await waitFor(() => expect(s.getByText("~/Documents")).toBeTruthy());
    fireEvent.click(s.getByRole("button", { name: "Use this folder" }));
    expect((screen.getByRole("textbox", { name: "Folder for /data" }) as HTMLInputElement).value).toBe(`${ROOT}/Documents`);
    fireEvent.click(within(screen.getByRole("form", { name: "Folder for /data" })).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(world.now.files[0]!.host_dir).toBe(`${ROOT}/Documents`));
  });
});

function host_(path: string) {
  const asked = decodeURIComponent(path.split("?path=")[1] ?? ROOT);
  return Promise.resolve(listing(asked));
}
