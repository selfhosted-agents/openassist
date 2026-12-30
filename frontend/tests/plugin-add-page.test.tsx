/* Adding by a typed source, on the Marketplace (`/plugins/marketplace?source=package`): a package's address and the pin the owner trusts, in the address of the page so a
 * refresh and Try again land on what was typed; each starts an install through the one route it has (`POST /plugins/install`) and opens the install's page. A refusal is said
 * on the page and the form stays. `/plugins/add`, the old add page, lands here with what its address carried. */
import { fireEvent, render, screen, waitFor, within, cleanup } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation, BrowserRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../src/kernel/lib/api";
import Plugins from "../src/surfaces/plugins/Plugins";
import AddFolder from "../src/surfaces/spaces/AddFolder";
import { App } from "../src/kernel/shell/App";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

const CHECKED = [
  { name: "filesystem", title: "Filesystem", tier: "low", version: "1.0.2", installed: false },
  { name: "google-workspace", title: "Google Workspace", tier: "medium", version: "sha256:0123456789ab", installed: true },
];
const SHA = "4a0b7e1d".repeat(8);
const URL = "https://example.test/toolkit-0.9.2.tgz";

type World = { checked: () => Promise<unknown>; install: () => Promise<unknown> };

function serve(over: Partial<World> = {}) {
  const w: World = { checked: () => Promise.resolve(CHECKED), install: () => Promise.resolve({ job: "j1" }), ...over };
  mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
    if (path === "/plugins/install" && init?.method === "POST") return w.install();
    if (path.startsWith("/plugins/install/")) return Promise.resolve({ state: "installing", step: "pulling" });
    if (path === "/plugins/checked") return w.checked();
    if (path === "/plugins") return Promise.resolve([]);
    return Promise.resolve({});
  });
}

function Where() {
  const at = useLocation();
  return <output data-testid="where">{at.pathname + at.search}</output>;
}

/** The state the router carries into the page it opened: the address Try again goes back to. */
function Carried() {
  return <output data-testid="carried">{JSON.stringify(useLocation().state)}</output>;
}

function open(path: string | { pathname: string; state: unknown } = "/plugins/add") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes><Route path="/plugins/*" element={<Plugins />} /></Routes><Where /><Carried />
    </MemoryRouter>);
}

const posts = () => mocks.api.mock.calls.filter(([, init]) => init?.method === "POST");

beforeEach(() => {
  mocks.api.mockReset();
});

describe("the old add page", () => {
  it.each([
    ["/plugins/add", "/plugins/marketplace"],
    ["/plugins/add?source=checked", "/plugins/marketplace"],
    ["/plugins/add?source=registry&name=io.github.owner%2Fserver", "/plugins/marketplace?source=registry&q=io.github.owner%2Fserver"],
    [`/plugins/add?source=package&url=${encodeURIComponent(URL)}&sha256=${SHA}`, `/plugins/marketplace?source=package&url=${encodeURIComponent(URL)}&sha256=${SHA}`],
  ])("%s lands on the Marketplace, with what it carried", async (old, now) => {
    serve();
    open(old);
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe(now));
    expect(within(await screen.findByRole("group", { name: "Where connectors come from" })).getAllByRole("button").map((b) => b.textContent))
      .toEqual(["All", "Checked list", "MCP registry", "Server line", "Packages", "GitHub"]);
  });
});

describe("the package", () => {
  const fill = async (url: string, sha: string) => {
    open("/plugins/marketplace?source=package");
    fireEvent.change(await screen.findByRole("textbox", { name: "Agent Plugin package URL" }), { target: { value: url } });
    fireEvent.change(screen.getByRole("textbox", { name: "SHA-256" }), { target: { value: sha } });
  };

  it("says the install refuses a download that does not match", async () => {
    serve();
    open("/plugins/marketplace?source=package");
    expect(await screen.findByText("The install refuses if the download doesn't match.")).toBeTruthy();
  });

  it("checks the package as package:<url>#sha256=<hex>, the digits lower-cased, and opens the install's page", async () => {
    serve();
    await fill(` ${URL} `, ` ${SHA.toUpperCase()} `);
    fireEvent.click(screen.getByRole("button", { name: "Check package" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/plugins/install/j1"));
    expect(posts()).toEqual([["/plugins/install", { method: "POST", body: { source: `package:${URL}#sha256=${SHA}` } }]]);
  });

  it("will not check a package with no pin, a short pin or an address that is not https, and sends nothing", async () => {
    serve();
    await fill(URL, "");
    const check = screen.getByRole("button", { name: "Check package" }) as HTMLButtonElement;
    expect(check.disabled).toBe(true);
    fireEvent.change(screen.getByRole("textbox", { name: "SHA-256" }), { target: { value: "4a0b7e1d" } });
    expect(screen.getByText("A SHA-256 is 64 hex digits.")).toBeTruthy();
    expect(check.disabled).toBe(true);
    fireEvent.change(screen.getByRole("textbox", { name: "SHA-256" }), { target: { value: SHA } });
    fireEvent.change(screen.getByRole("textbox", { name: "Agent Plugin package URL" }), { target: { value: "http://example.test/a.tgz" } });
    expect(check.disabled).toBe(true);
    fireEvent.submit(check.closest("form")!);
    expect(posts()).toEqual([]);
  });

  it("says the console's own sentence when the package is refused, and keeps both fields", async () => {
    serve({ install: () => Promise.reject(new ApiError(400, "a package is named as package:https://<host>/<path>#sha256=<64 hex digits>")) });
    await fill(URL, SHA);
    fireEvent.click(screen.getByRole("button", { name: "Check package" }));
    expect(await screen.findByText(/^Not started: a package is named as package:https/)).toBeTruthy();
    expect((screen.getByRole("textbox", { name: "Agent Plugin package URL" }) as HTMLInputElement).value).toBe(URL);
    expect((screen.getByRole("textbox", { name: "SHA-256" }) as HTMLInputElement).value).toBe(SHA);
  });
});

describe("the address of a package", () => {
  const check = () => screen.getByRole("button", { name: "Check package" }) as HTMLButtonElement;
  const typedAddress = async (url: string) => {
    open("/plugins/marketplace?source=package");
    fireEvent.change(await screen.findByRole("textbox", { name: "Agent Plugin package URL" }), { target: { value: url } });
    fireEvent.change(screen.getByRole("textbox", { name: "SHA-256" }), { target: { value: SHA } });
  };

  it.each([
    ["a port", "https://h.example:8443/x.tgz"], ["a query", "https://h.example/x.tgz?raw=1"], ["an upper-case host", "https://H.example/x.tgz"],
    ["a user name", "https://u@h.example/x.tgz"], ["no path", "https://example.com"], ["a fragment", "https://h.example/x.tgz#frag"],
    ["a dot segment", "https://h.example/a/../x.tgz"], ["an escaped dot segment", "https://h.example/a/%2e%2e/x.tgz"], ["http", "http://h.example/x.tgz"],
  ])("will not check an address with %s: the field says what an address is, and nothing is sent", async (_, url) => {
    serve();
    await typedAddress(url);
    expect(screen.getByText(/^An address is https:\/\/<host>\/<path>/)).toBeTruthy();
    expect(check().disabled).toBe(true);
    fireEvent.submit(check().closest("form")!);
    expect(posts()).toEqual([]);
  });

  it("will not check an address over 450 characters, and says so", async () => {
    serve();
    await typedAddress(`https://h.example/${"a".repeat(440)}.tgz`);
    expect(screen.getByText("An address is at most 450 characters.")).toBeTruthy();
    expect(check().disabled).toBe(true);
  });

  it("takes the address the console takes: a host with a hyphen and dots, a path of several segments with the characters a file name has", async () => {
    serve();
    await typedAddress("https://github.com/owner/repo/releases/download/v0.9.2/toolkit-0.9.2_linux+x64.tgz");
    expect(screen.queryByText(/^An address is/)).toBeNull();
    expect(check().disabled).toBe(false);
  });
});

describe("Try again", () => {
  const AGAIN = "/plugins/marketplace?source=package&url=https%3A%2F%2Fexample.test%2Ftoolkit-0.9.2.tgz&sha256=" + SHA;

  it("hands the install's page the address of what was typed, and the Marketplace restores it", async () => {
    serve();
    open("/plugins/marketplace?source=package");
    fireEvent.change(await screen.findByRole("textbox", { name: "Agent Plugin package URL" }), { target: { value: URL } });
    fireEvent.change(screen.getByRole("textbox", { name: "SHA-256" }), { target: { value: SHA } });
    fireEvent.click(screen.getByRole("button", { name: "Check package" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/plugins/install/j1"));
    expect(JSON.parse(screen.getByTestId("carried").textContent!)).toEqual({ again: AGAIN });
  });

  it.each([
    ["package", `/plugins/marketplace?source=package&url=https%3A%2F%2Fexample.test%2Ftoolkit-0.9.2.tgz&sha256=${"4a0b7e1d".repeat(8)}`, "Check package"],
    ["github", `/plugins/marketplace?source=github&repo=owner%2Fname&tag=v1.0.2&sha256=${"4a0b7e1d".repeat(8)}`, "Check repository"],
  ])("a link that pre-fills the %s form posts nothing: the install starts on the owner's tap and not before", async (_, link, button) => {
    serve();
    open(link);
    const tap = await screen.findByRole("button", { name: button });
    expect((tap as HTMLButtonElement).disabled).toBe(false);
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(posts()).toEqual([]);
    fireEvent.click(tap);
    await waitFor(() => expect(posts().length).toBe(1));
  });

  it("brings back the typed address and pin on the Package form", async () => {
    serve();
    open(AGAIN);
    expect((await screen.findByRole("textbox", { name: "Agent Plugin package URL" }) as HTMLInputElement).value).toBe(URL);
    expect((screen.getByRole("textbox", { name: "SHA-256" }) as HTMLInputElement).value).toBe(SHA);
    expect((screen.getByRole("button", { name: "Check package" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("is the link on a failed install's page, to the address it was given, and to the Marketplace for any other state", async () => {
    serve({ install: () => Promise.resolve({ job: "j1" }) });
    mocks.api.mockImplementation((path: string) => path.startsWith("/plugins/install/")
      ? Promise.resolve({ state: "failed", step: "pulling", error: "the package is not the one the sha256 names" }) : Promise.resolve([]));
    const shown = open({ pathname: "/plugins/install/j1", state: { again: AGAIN } });
    expect((await screen.findByRole("link", { name: "Try again" })).getAttribute("href")).toBe(AGAIN);
    shown.unmount();
    const update = open({ pathname: "/plugins/install/j1", state: { again: "/plugins/folder-reader" } });
    expect((await screen.findByRole("link", { name: "Try again" })).getAttribute("href")).toBe("/plugins/folder-reader");
    update.unmount();
    for (const again of ["https://evil.example/plugins/add", "/settings", "/plugins/Folder Reader", "/plugins/a/b", "//evil.example", 7, null]) {
      const other = open({ pathname: "/plugins/install/j1", state: { again } });
      expect((await screen.findByRole("link", { name: "Try again" })).getAttribute("href")).toBe("/plugins/marketplace");
      other.unmount();
    }
  });
});

describe("add github", () => {
  const SHA = "4a0b7e1d".repeat(8);
  const ARCHIVE = "https://codeload.github.com/owner/name/tar.gz/refs/tags/v1.0.2";

  function Where() {
    const at = useLocation();
    return <><output data-testid="where">{at.pathname + at.search}</output><output data-testid="carried">{JSON.stringify(at.state)}</output></>;
  }

  const open = (path = "/plugins/marketplace?source=github") => render(
    <MemoryRouter initialEntries={[path]}>
      <Routes><Route path="/plugins/*" element={<Plugins />} /></Routes><Where />
    </MemoryRouter>);
  const posts = () => mocks.api.mock.calls.filter(([, init]) => init?.method === "POST");
  const field = (name: string) => screen.getByRole("textbox", { name }) as HTMLInputElement;
  const check = () => screen.getByRole("button", { name: "Check repository" }) as HTMLButtonElement;
  const fill = async (repo: string, tag: string, sha = SHA) => {
    fireEvent.change(await screen.findByRole("textbox", { name: "GitHub repository" }), { target: { value: repo } });
    fireEvent.change(field("Release tag"), { target: { value: tag } });
    fireEvent.change(field("SHA-256"), { target: { value: sha } });
  };

  beforeEach(() => {
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string, init?: { method?: string }) =>
      path === "/plugins/install" && init?.method === "POST" ? Promise.resolve({ job: "j1" }) : Promise.resolve([]));
  });

  describe("the source", () => {
    it("is the Marketplace's last source, after Packages", async () => {
      open("/plugins/marketplace");
      const group = await screen.findByRole("group", { name: "Where connectors come from" });
      expect([...group.querySelectorAll("button")].map((b) => b.textContent)).toEqual(["All", "Checked list", "MCP registry", "Server line", "Packages", "GitHub"]);
    });

    it("says before anything is typed that unchecked code installs at the high tier, every tool at Ask, folders read-only", async () => {
      open();
      expect((await screen.findByRole("note")).textContent).toBe("Unchecked code installs at the high tier: every tool starts at Ask and folders are read-only.");
    });

    it("says the archive is the tag's files and not a release asset, with the size the console reads", async () => {
      open();
      expect(await screen.findByText("GitHub serves the tag's archive: the files at that tag, not a release asset, and at most 256 kB.")).toBeTruthy();
    });
  });

  describe("what is sent", () => {
    it.each([
      ["owner/name"], ["github.com/owner/name"], ["https://github.com/owner/name"], ["https://github.com/owner/name.git"], ["  https://github.com/owner/name/  "],
    ])("a repository typed as %s is the tag's archive at codeload.github.com, pinned, through the Package route", async (typed) => {
      open();
      await fill(typed, " v1.0.2 ", SHA.toUpperCase());
      fireEvent.click(check());
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/plugins/install/j1"));
      expect(posts()).toEqual([["/plugins/install", { method: "POST", body: { source: `package:${ARCHIVE}#sha256=${SHA}` } }]]);
    });

    it("takes a tag with a slash and the characters a tag has", async () => {
      open();
      await fill("owner/name", "release/2.0.0-rc.1+build");
      expect(check().disabled).toBe(false);
      fireEvent.click(check());
      await waitFor(() => expect(posts().length).toBe(1));
      expect((posts()[0]![1] as { body: { source: string } }).body.source).toBe(`package:https://codeload.github.com/owner/name/tar.gz/refs/tags/release/2.0.0-rc.1+build#sha256=${SHA}`);
    });
  });

  describe("what is not sent", () => {
    it.each([["name"], ["https://gitlab.com/owner/name"], ["owner/na me"], ["owner/name/extra"], ["http://github.com/owner/name"]])(
      "will not check a repository typed as %s, says what one is, and sends nothing", async (typed) => {
        open();
        await fill(typed, "v1.0.2");
        expect(screen.getByText("A repository is owner/name, or its github.com address.")).toBeTruthy();
        expect(check().disabled).toBe(true);
        fireEvent.submit(check().closest("form")!);
        expect(posts()).toEqual([]);
      });

    it.each([["v1 0"], ["v1?x=1"], ["v1#2"], ["../x"], ["a//b"], ["."]])("will not check a tag typed as %s, and says what a tag is", async (tag) => {
      open();
      await fill("owner/name", tag);
      expect(check().disabled).toBe(true);
      expect(screen.getByText("A tag is letters, digits and . _ - + @ only, with / between its parts.")).toBeTruthy();
      expect(posts()).toEqual([]);
    });

    it("will not check an archive address over 450 characters, and says so", async () => {
      open();
      await fill("owner/name", "t".repeat(440));
      expect(screen.getByText("An address is at most 450 characters.")).toBeTruthy();
      expect(check().disabled).toBe(true);
    });

    it("will not check without a full pin", async () => {
      open();
      await fill("owner/name", "v1.0.2", "4a0b");
      expect(screen.getByText("A SHA-256 is 64 hex digits.")).toBeTruthy();
      expect(check().disabled).toBe(true);
    });
  });

  describe("Try again", () => {
    it("hands the install's page the address of what was typed, and the form is restored from it", async () => {
      open();
      await fill("owner/name", "v1.0.2");
      fireEvent.click(check());
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/plugins/install/j1"));
      const again = (JSON.parse(screen.getByTestId("carried").textContent!) as { again: string }).again;
      expect(again).toBe(`/plugins/marketplace?source=github&repo=owner%2Fname&tag=v1.0.2&sha256=${SHA}`);
      mocks.api.mockReset();
      mocks.api.mockImplementation(() => Promise.resolve([]));
      open(again);
      expect((await screen.findByRole("textbox", { name: "GitHub repository" }) as HTMLInputElement).value).toBe("owner/name");
      expect(field("Release tag").value).toBe("v1.0.2");
      expect(field("SHA-256").value).toBe(SHA);
      expect(check().disabled).toBe(false);
    });
  });
});

describe("add folder", () => {
  const ROOT = "/Users/example";
  const HOST: Record<string, string[]> = {
    [ROOT]: ["Documents", "Downloads", "code"],
    [`${ROOT}/Documents`]: ["Notes", "Receipts"],
    [`${ROOT}/Documents/Notes`]: [],
  };
  const listing = (path: string) => ({ path, root: ROOT, folders: HOST[path] ?? [], truncated: false, pickable: path !== ROOT, home: true });

  type Init = { method?: string; body?: unknown };
  /** The fake host and the route: `GET /folders` lists a path it holds; the POST answers as `post` says, and every call is kept. */
  function serve(post: (body: unknown) => Promise<unknown> = () => Promise.resolve({ files: [] })) {
    mocks.api.mockImplementation((path: string, init?: Init) => {
      if (init?.method === "POST") return post(init.body);
      const asked = decodeURIComponent(path.split("?path=")[1] ?? ROOT);
      return asked in HOST ? Promise.resolve(listing(asked)) : Promise.reject(new ApiError(400, `'${asked}' is at or under /etc, which the kernel or the system keeps and no room is given`, "mount_system"));
    });
  }
  const posts = () => mocks.api.mock.calls.filter(([, init]) => (init as Init | undefined)?.method === "POST") as [string, Init][];

  const onAdded = vi.fn();
  const onClose = vi.fn();
  const open = (over: Partial<Parameters<typeof AddFolder>[0]> = {}) =>
    render(<AddFolder plugin="filesystem" title="Filesystem" ceiling="rw" high={false} onAdded={onAdded} onClose={onClose} {...over} />);
  const sheet = async () => within(await screen.findByRole("dialog", { name: "Add a folder" }));
  const into = async (s: ReturnType<typeof within>, ...names: string[]) => {
    for (const name of names) fireEvent.click(await s.findByRole("button", { name }));
  };
  const add = (s: ReturnType<typeof within>, name: string) => s.getByRole("button", { name: `Add ${name}` }) as HTMLButtonElement;

  beforeEach(() => { mocks.api.mockReset(); onAdded.mockReset(); onClose.mockReset(); });

  describe("the Add a folder sheet", () => {
    it("says what the connector sees, offers the tree, and adds nothing until a folder is chosen", async () => {
      serve();
      open();
      const s = await sheet();
      expect(screen.getByText("Filesystem sees this folder and everything inside it, and nothing above it.")).toBeTruthy();
      expect(within(await s.findByRole("list", { name: "folders" })).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Documents", "Downloads", "code"]);
      expect(add(s, "folder").disabled).toBe(true);
      expect(s.getByText(/open a folder inside it to pick one/)).toBeTruthy();
      expect(screen.queryByText(/macOS will ask/)).toBeNull();
      expect(posts()).toEqual([]);
    });

    it("only claims what is true: the room gets it at the next start, and the folder can be taken back from the list", async () => {
      serve();
      open();
      await sheet();
      expect(screen.getByText("Filesystem gets it the next time its room starts. You can take the folder back from this list.")).toBeTruthy();
    });

    it("adds the folder it is in, named on the button, read-only by default, and tells the caller", async () => {
      serve();
      open();
      const s = await sheet();
      await into(s, "Documents");
      await waitFor(() => expect(add(s, "Documents").disabled).toBe(false));
      expect(s.getByRole("button", { name: "Read-only" }).getAttribute("aria-pressed")).toBe("true");
      fireEvent.click(add(s, "Documents"));
      await waitFor(() => expect(onAdded).toHaveBeenCalledTimes(1));
      expect(posts()).toEqual([["/plugins/filesystem/folders", { method: "POST", body: { host_dir: `${ROOT}/Documents`, mode: "ro" } }]]);
    });

    it("adds a folder further down the tree by its whole path", async () => {
      serve();
      open();
      const s = await sheet();
      await into(s, "Documents", "Notes");
      await waitFor(() => expect(add(s, "Notes").disabled).toBe(false));
      fireEvent.click(add(s, "Notes"));
      await waitFor(() => expect(posts()).toHaveLength(1));
      expect((posts()[0]![1].body as { host_dir: string }).host_dir).toBe(`${ROOT}/Documents/Notes`);
    });

    it("sends no mode when the owner widens it to what the slot was accepted with, and ro when it is tightened", async () => {
      serve();
      open();
      const s = await sheet();
      await into(s, "Documents");
      await waitFor(() => expect(add(s, "Documents").disabled).toBe(false));
      fireEvent.click(s.getByRole("button", { name: "Read-write" }));
      expect(s.getByRole("button", { name: "Read-write" }).getAttribute("aria-pressed")).toBe("true");
      fireEvent.click(add(s, "Documents"));
      await waitFor(() => expect(posts()).toHaveLength(1));
      expect(posts()[0]![1].body).toEqual({ host_dir: `${ROOT}/Documents` });
    });

    it("offers no read-write for a slot accepted read-only, and says why", async () => {
      serve();
      open({ ceiling: "ro" });
      const s = await sheet();
      expect(s.queryByRole("button", { name: "Read-write" })).toBeNull();
      expect(s.getByText("Read-only: Filesystem was accepted that way.")).toBeTruthy();
      await into(s, "Documents");
      await waitFor(() => expect(add(s, "Documents").disabled).toBe(false));
      fireEvent.click(add(s, "Documents"));
      await waitFor(() => expect(posts()).toHaveLength(1));
      expect(posts()[0]![1].body).toEqual({ host_dir: `${ROOT}/Documents` });
    });

    it("holds read-write off for a high tier and says so", async () => {
      serve();
      open({ high: true });
      const s = await sheet();
      expect((s.getByRole("button", { name: "Read-write" }) as HTMLButtonElement).disabled).toBe(true);
      expect(s.getByText("A high tier is given its folders read-only.")).toBeTruthy();
    });

    it("shows the route's sentence when it refuses, keeps the sheet open and the button usable, and tells the caller nothing", async () => {
      const full = "filesystem takes at most 8 folders and has 8. Take one back to add another.";
      serve(() => Promise.reject(new ApiError(409, full, "slot_full")));
      open();
      const s = await sheet();
      await into(s, "Documents");
      await waitFor(() => expect(add(s, "Documents").disabled).toBe(false));
      fireEvent.click(add(s, "Documents"));
      expect((await s.findByRole("alert")).textContent).toBe(`Not added: ${full}`);
      expect(onAdded).not.toHaveBeenCalled();
      expect(onClose).not.toHaveBeenCalled();
      expect(add(s, "Documents").disabled).toBe(false);
    });

    it("a cancelled password sheet says what was cancelled, not the act's words bare", async () => {
      const act = "Add the folder /Users/example/Documents for Filesystem, read-only";
      serve(() => Promise.reject(Object.assign(new ApiError(403, act, "presence_required"), { declined: true })));
      open();
      const s = await sheet();
      await into(s, "Documents");
      await waitFor(() => expect(add(s, "Documents").disabled).toBe(false));
      fireEvent.click(add(s, "Documents"));
      expect((await s.findByRole("alert")).textContent).toBe(`Not saved: you cancelled “${act}”.`);
    });

    it("shows a refusal of the broker's own about a place in the tree as its sentence, with the way back to the start", async () => {
      serve();
      open();
      const s = await sheet();
      mocks.api.mockImplementation(() => Promise.reject(new ApiError(400, "'/Users/example/.ssh' is in a hidden folder of a home folder (one whose name starts with a dot)", "mount_home_private")));
      await into(s, "Documents");
      expect((await s.findByRole("alert")).textContent).toContain("is in a hidden folder of a home folder");
      expect(add(s, "folder").disabled).toBe(true);
    });

    it("says the add is under way and takes no second tap while it is", async () => {
      let done: (v: unknown) => void = () => {};
      serve(() => new Promise((resolve) => { done = resolve; }));
      open();
      const s = await sheet();
      await into(s, "Documents");
      await waitFor(() => expect(add(s, "Documents").disabled).toBe(false));
      fireEvent.click(add(s, "Documents"));
      const busy = await s.findByRole("button", { name: "Adding…" });
      fireEvent.click(busy);
      expect(posts()).toHaveLength(1);
      done({ files: [] });
      await waitFor(() => expect(onAdded).toHaveBeenCalledTimes(1));
    });

    it("closes without adding when cancelled", async () => {
      serve();
      open();
      const s = await sheet();
      fireEvent.click(s.getByRole("button", { name: "Cancel" }));
      expect(onClose).toHaveBeenCalledTimes(1);
      expect(posts()).toEqual([]);
    });
  });
});

describe("marketplace page", () => {
  const CHECKED = [{ name: "filesystem", title: "Filesystem", tier: "low", version: "1.0.2", installed: false, blurb: "Folders you pick on this Mac." }];

  const serve = () =>
    mocks.api.mockImplementation((path: string) =>
      Promise.resolve(path === "/plugins/checked" ? CHECKED
        : path === "/plugins" || path.startsWith("/approvals") || path === "/spaces" ? [] : path === "/settings" ? { settings: [] } : {}));

  const visit = (path: string) => render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);

  beforeEach(() => { mocks.api.mockReset(); cleanup(); });

  describe("the Marketplace", () => {
    it.each(["/plugins/marketplace", "/discover", "/marketplace", "/plugins/discover"])("opens at %s under the Connectors head, with its two tabs and Connectors lit", async (path) => {
      serve();
      visit(path);
      expect((await screen.findByRole("heading", { level: 1 })).textContent).toBe("Connectors");
      expect(await screen.findByText("Filesystem")).toBeTruthy();
      expect(screen.getByRole("navigation", { name: "Connectors views" })).toBeTruthy();
      expect(screen.getByRole("link", { name: "Marketplace" }).getAttribute("aria-current")).toBe("page");
      expect(screen.queryByRole("heading", { level: 2, name: "Space templates" })).toBeNull();
    });
  });
});

describe("marketplace", () => {
  const CHECKED = [
    { name: "filesystem", title: "Filesystem", tier: "low", version: "1.0.2", installed: false, blurb: "Folders you pick on this Mac.", by: "modelcontextprotocol/servers" },
    { name: "google-workspace", title: "Google Workspace", tier: "medium", version: "2.2.1", installed: true, blurb: "Gmail and Calendar, with drafts and send.", by: "taylorwilsdon/google_workspace_mcp" },
    { name: "github", title: "GitHub", tier: "medium", version: "2.0.3", installed: false },
  ];

  const Where = () => { const at = useLocation(); return <><output data-testid="where">{at.pathname + at.search}</output><output data-testid="carried">{JSON.stringify(at.state)}</output></>; };
  const open = (path = "/plugins/marketplace") => render(
    <MemoryRouter initialEntries={[path]}><Routes><Route path="/plugins/*" element={<Plugins />} /></Routes><Where /></MemoryRouter>);
  const posts = () => mocks.api.mock.calls.filter(([, init]) => init?.method === "POST");
  const searches = () => mocks.api.mock.calls.map(([path]) => String(path)).filter((path) => path.startsWith("/plugins/registry"));

  const hit = (name: string, over: Record<string, unknown> = {}) => ({
    name, source: `registry:${name}`, title: name.split("/")[1], publisher: `${name.split("/")[0]!.split(".").reverse().join(".")}`, description: `${name} does a thing.`,
    version: "1.0.0", repository: "", installable: true, status: "active", plugin: name.split("/")[1], installed: false, ...over,
  });
  const SLACK = {
    query: "slack", more: false, servers: [
      hit("io.github.ann/slack-mcp", { publisher: "ann on GitHub", title: "Slack MCP" }),
      hit("ai.remote/slack", { installable: false, why: "This server runs elsewhere and publishes no package, so it has nothing to run in a room of yours." }),
    ],
  };

  function serve(over: { checked?: () => Promise<unknown>; install?: () => Promise<unknown>; registry?: (q: string) => Promise<unknown> } = {}) {
    mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
      if (path === "/plugins/install" && init?.method === "POST") return (over.install ?? (() => Promise.resolve({ job: "j1" })))();
      if (path.startsWith("/plugins/registry?")) return (over.registry ?? (() => Promise.resolve(SLACK)))(new URLSearchParams(path.split("?")[1]).get("q") ?? "");
      if (path === "/plugins/checked") return (over.checked ?? (() => Promise.resolve(CHECKED)))();
      if (path === "/plugins") return Promise.resolve([{ name: "google-workspace" }]);
      return Promise.resolve([]);
    });
  }

  beforeEach(() => { mocks.api.mockReset(); });

  describe("the page", () => {
    it("breaks a repository path where a person would, never in the middle of a word", async () => {
      serve();
      open();
      await screen.findByText("Filesystem");
      const by = screen.getAllByTestId("checked-by").find((el) => el.textContent === "taylorwilsdon/google_workspace_mcp")!;
      expect(by.className).not.toContain("anywhere");
      expect([...by.querySelectorAll("wbr")]).toHaveLength(3);           // after "/", "google_" and "workspace_": the text is whole, the breaks are between its parts
      expect(by.innerHTML.replace(/<span[^>]*>|<\/span>/g, "")).toBe("taylorwilsdon/<wbr>google_<wbr>workspace_<wbr>mcp");
    });

    it("offers the filters and the path, and none of the four explainer cards, the integrations note or the space templates", async () => {
      serve();
      open();
      await screen.findByText("Filesystem");
      const sources = within(screen.getByRole("group", { name: "Where connectors come from" }));
      expect(sources.getAllByRole("button").map((b) => b.textContent)).toEqual(["All", "Checked list", "MCP registry", "Server line", "Packages", "GitHub"]);
      expect(sources.getByRole("button", { name: "All" }).getAttribute("aria-pressed")).toBe("true");
      expect(within(screen.getByRole("list", { name: "Marketplace steps" })).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Browse", "›Install", "›Scope", "›First use"]);
      expect(screen.queryByRole("note")).toBeNull();
      expect(screen.queryByText(/doesn't build integrations/)).toBeNull();
      expect(screen.queryByText("Space templates")).toBeNull();
      expect(screen.queryByText(/Reviewed by us/)).toBeNull();
    });

    it("is the Connectors door's second tab, Marketplace, with Installed's count, and the old Discover address lands on it", async () => {
      serve();
      const first = open("/plugins/discover");
      await screen.findByText("Filesystem");
      expect(screen.getByTestId("where").textContent).toBe("/plugins/marketplace");
      const tabs = within(screen.getByRole("navigation", { name: "Connectors views" }));
      expect(tabs.getAllByRole("link").map((a) => a.textContent)).toEqual(["Installed1", "Marketplace"]);
      expect(tabs.getByRole("link", { name: "Marketplace" }).getAttribute("aria-current")).toBe("page");
      first.unmount();
    });

    it("lists the checked entries with their tier, blurb and repository, and an entry that is installed is a fact on its line", async () => {
      serve();
      open();
      const card = (await screen.findByText("Filesystem")).closest("li")!;
      expect(within(card).getByText("Folders you pick on this Mac.")).toBeTruthy();
      expect(within(card).getByText("modelcontextprotocol/servers")).toBeTruthy();
      expect(within(card).getByText("Low risk")).toBeTruthy();
      expect(within(card).getByRole("button", { name: "Add filesystem" })).toBeTruthy();
      const list = within(screen.getByRole("list", { name: "the checked list" }));
      const google = list.getByText("Google Workspace").closest("li")!;
      expect(within(google).getByText("Installed")).toBeTruthy();
      expect(within(google).queryByRole("button")).toBeNull();
      // An entry with no blurb draws no line for one.
      expect(within(list.getByText("GitHub").closest("li")!).queryByText(/Gmail/)).toBeNull();
    });
  });

  describe("search and the filters", () => {
    it("searches the checked list by name and by its blurb, and says when nothing on it matches", async () => {
      serve({ registry: () => Promise.resolve({ query: "", servers: [], more: false }) });
      open();
      await screen.findByText("Filesystem");
      const box = screen.getByRole("searchbox", { name: "Search connectors" });
      fireEvent.change(box, { target: { value: "calendar" } });
      expect(screen.queryByText("Filesystem")).toBeNull();
      expect(screen.getByText("Google Workspace")).toBeTruthy();
      fireEvent.change(box, { target: { value: "zzz" } });
      expect(screen.getByText("Nothing on the checked list matches.")).toBeTruthy();
      expect(screen.getByTestId("where").textContent).toBe("/plugins/marketplace?q=zzz");
    });

    it("keeps every key and the caret as a browser types them, while the address follows the box", async () => {
      // The app's router (`main.tsx`) moves the address in a transition; a box driven by the address loses keys and its caret there, which `fireEvent.change` cannot show.
      serve({ registry: (q) => Promise.resolve({ query: q, servers: [], more: false }) });
      window.history.replaceState(null, "", "/plugins/marketplace");
      render(<BrowserRouter><Routes><Route path="/plugins/*" element={<Plugins />} /></Routes></BrowserRouter>);
      const box = await screen.findByRole("searchbox", { name: "Search connectors" }) as HTMLInputElement;
      const write = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
      /* One key, as a browser puts it: into what the box shows now, at its caret, and no render waited for before the next one. */
      const key = (letter: string) => {
        const at = box.selectionStart ?? box.value.length;
        write.call(box, box.value.slice(0, at) + letter + box.value.slice(at));
        box.setSelectionRange(at + 1, at + 1);
        box.dispatchEvent(new Event("input", { bubbles: true }));
      };
      key("s"); key("l"); key("c"); key("k");
      expect(box.value).toBe("slck");
      box.setSelectionRange(2, 2);
      key("a");
      expect([box.value, box.selectionStart]).toEqual(["slack", 3]);
      await waitFor(() => expect(window.location.search).toBe("?q=slack"));
      expect([box.value, box.selectionStart]).toEqual(["slack", 3]);
    });

    it("searches the MCP registry by what was typed once the typing stops, the servers that run here first, and Add starts that install", async () => {
      serve();
      open();
      await screen.findByText("Filesystem");
      fireEvent.change(screen.getByRole("searchbox", { name: "Search connectors" }), { target: { value: "s" } });
      fireEvent.change(screen.getByRole("searchbox", { name: "Search connectors" }), { target: { value: "slack" } });
      const found = await screen.findByRole("region", { name: "From the MCP registry" });
      expect(await within(found).findByText("2 servers in the MCP registry match \u201cslack\u201d \u00b7 1 can run here.")).toBeTruthy();
      expect(searches()).toEqual(["/plugins/registry?q=slack"]);
      const card = within(within(found).getByRole("list", { name: "servers that can run here" })).getByText("Slack MCP").closest("li")!;
      expect(within(card).getByText("by ann on GitHub")).toBeTruthy();
      expect(within(card).getByText("io.github.ann/slack-mcp does a thing.")).toBeTruthy();
      // One that cannot run here says why, folded, and has nothing to tap.
      const cannot = within(found).getByRole("list", { name: "servers that can't run here yet", hidden: true });
      expect(within(cannot).getByText(/runs elsewhere and publishes no package/)).toBeTruthy();
      expect(within(cannot).queryByRole("button", { hidden: true })).toBeNull();
      fireEvent.click(within(card).getByRole("button", { name: "Add io.github.ann/slack-mcp" }));
      await waitFor(() => expect(posts()).toHaveLength(1));
      expect(posts()[0]![1].body).toEqual({ source: "registry:io.github.ann/slack-mcp" });
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/plugins/install/j1"));
      expect(JSON.parse(screen.getByTestId("carried").textContent!)).toEqual({ again: "/plugins/marketplace?q=slack" });
    });

    it("says inline when the registry could not be searched, keeps the words, and Retry asks again", async () => {
      let tries = 0;
      serve({ registry: () => (++tries === 1 ? Promise.reject(new ApiError(503, "The registry could not be asked: the edge is down.")) : Promise.resolve(SLACK)) });
      open("/plugins/marketplace?source=registry&q=slack");
      expect(await screen.findByText("Couldn't search the MCP registry: The registry could not be asked: the edge is down.")).toBeTruthy();
      expect((screen.getByRole("searchbox", { name: "Search connectors" }) as HTMLInputElement).value).toBe("slack");
      fireEvent.click(screen.getByRole("button", { name: "Retry" }));
      expect(await screen.findByText("Slack MCP")).toBeTruthy();
    });

    it("says when nothing in the registry is named like the words, beside the box that still holds them", async () => {
      serve({ registry: (q) => Promise.resolve({ query: q, servers: [], more: false }) });
      open("/plugins/marketplace?source=registry&q=io.github.example-made-up%2Fweather-mcp");
      expect(await screen.findByText("Nothing in the MCP registry is named like \u201cio.github.example-made-up/weather-mcp\u201d.")).toBeTruthy();
      expect((screen.getByRole("searchbox", { name: "Search connectors" }) as HTMLInputElement).value).toBe("io.github.example-made-up/weather-mcp");
      expect(posts()).toEqual([]);
    });

    it("the MCP registry filter lists no checked card and says what the registry is before anything is typed", async () => {
      serve();
      open();
      await screen.findByText("Filesystem");
      fireEvent.click(screen.getByRole("button", { name: "MCP registry" }));
      expect(screen.getByTestId("where").textContent).toBe("/plugins/marketplace?source=registry");
      expect(screen.queryByText("Filesystem")).toBeNull();
      expect(screen.getByText("Type a name to search the MCP registry.")).toBeTruthy();
      expect(searches()).toEqual([]);
    });

    it.each([
      ["Packages", "package", "Agent Plugin package URL"],
      ["GitHub", "github", "GitHub repository"],
    ])("a tap on %s shows its own form on this page, in place of the catalog and the box", async (title, source, field) => {
      serve();
      open();
      await screen.findByText("Filesystem");
      fireEvent.click(screen.getByRole("button", { name: title }));
      expect(screen.getByTestId("where").textContent).toBe(`/plugins/marketplace?source=${source}`);
      expect(await screen.findByRole("textbox", { name: field })).toBeTruthy();
      expect(screen.queryByText("Filesystem")).toBeNull();
      expect(screen.queryByRole("searchbox", { name: "Search connectors" })).toBeNull();
      expect(screen.getByRole("button", { name: title }).getAttribute("aria-pressed")).toBe("true");
    });

    it("a pasted GitHub address is offered to the GitHub form with the repository filled in, and searched for nowhere", async () => {
      serve();
      open();
      await screen.findByText("Filesystem");
      fireEvent.change(screen.getByRole("searchbox", { name: "Search connectors" }), { target: { value: "https://github.com/owner/name" } });
      fireEvent.click(await screen.findByRole("button", { name: "Add from GitHub" }));
      expect(screen.getByTestId("where").textContent).toBe("/plugins/marketplace?source=github&repo=owner%2Fname");
      expect((await screen.findByRole("textbox", { name: "GitHub repository" }) as HTMLInputElement).value).toBe("owner/name");
      expect(searches()).toEqual([]);
    });

    it("a second tap on the pressed source shows the checked list again", async () => {
      serve();
      open("/plugins/marketplace?source=registry");
      const chip = await screen.findByRole("button", { name: "MCP registry" });
      expect(chip.getAttribute("aria-pressed")).toBe("true");
      fireEvent.click(chip);
      expect(await screen.findByText("Filesystem")).toBeTruthy();
      expect(screen.getByTestId("where").textContent).toBe("/plugins/marketplace");
    });

    it("the old Add page's address is this page, with what it carried: a registry name as the search", async () => {
      serve({ registry: (q) => Promise.resolve({ query: q, servers: [], more: false }) });
      open("/plugins/add?source=registry&name=io.github.owner%2Fserver");
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/plugins/marketplace?source=registry&q=io.github.owner%2Fserver"));
      expect(await screen.findByRole("navigation", { name: "Connectors views" })).toBeTruthy();
    });
  });

  describe("Add", () => {
    it("starts the install of the entry tapped, and Try again on its page comes back to the Marketplace", async () => {
      serve();
      open();
      fireEvent.click(await screen.findByRole("button", { name: "Add filesystem" }));
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/plugins/install/j1"));
      expect(posts()).toEqual([["/plugins/install", { method: "POST", body: { source: "checked:filesystem" } }]]);
      expect(JSON.parse(screen.getByTestId("carried").textContent!)).toEqual({ again: "/plugins/marketplace" });
    });

    it("says why an install did not start and stays on the Marketplace", async () => {
      serve({ install: () => Promise.reject(new ApiError(503, "the checked list could not be read")) });
      open();
      fireEvent.click(await screen.findByRole("button", { name: "Add filesystem" }));
      expect(await screen.findByText("Not started: the checked list could not be read")).toBeTruthy();
      expect(screen.getByTestId("where").textContent).toBe("/plugins/marketplace");
    });

    it("draws skeletons while the list is read, and says why it could not be read", async () => {
      serve({ checked: () => new Promise(() => {}) });
      const first = open();
      await waitFor(() => expect(document.querySelectorAll(".skeleton").length).toBe(2));
      first.unmount();
      serve({ checked: () => Promise.reject(new ApiError(503, "the checked list is not readable")) });
      open();
      expect(await screen.findByText("Could not read the checked list: the checked list is not readable")).toBeTruthy();
    });
  });
});

describe("a server's line", () => {
  const PASTED = "GITHUB_TOKEN=ghp_secretvalue npx -y @scope/server-x";

  it("pasted into the box opens its own form with the line, and the line never reaches the address", async () => {
    serve();
    open("/plugins/marketplace");
    fireEvent.change(await screen.findByRole("searchbox", { name: "Search connectors" }), { target: { value: PASTED } });
    const box = await screen.findByRole("textbox", { name: "The server's line" }) as HTMLTextAreaElement;
    expect(box.value).toBe(PASTED);
    expect(screen.getByTestId("where").textContent).toBe("/plugins/marketplace?source=line");
    fireEvent.click(screen.getByRole("button", { name: "Check server" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/plugins/install/j1"));
    expect(posts()).toEqual([["/plugins/install", { method: "POST", body: { source: `line:${PASTED}` } }]]);
    expect(screen.getByTestId("carried").textContent).not.toContain("ghp_");
  });

  it("says the console's own sentence when a line cannot be pinned, and keeps the line", async () => {
    serve({ install: () => Promise.reject(new ApiError(400, "mcp/fetch is named by a tag, which can change under it")) });
    open("/plugins/marketplace?source=line");
    fireEvent.change(await screen.findByRole("textbox", { name: "The server's line" }), { target: { value: "docker run -i --rm mcp/fetch" } });
    fireEvent.click(screen.getByRole("button", { name: "Check server" }));
    expect(await screen.findByText(/^Not started: mcp\/fetch is named by a tag/)).toBeTruthy();
    expect((screen.getByRole("textbox", { name: "The server's line" }) as HTMLTextAreaElement).value).toBe("docker run -i --rm mcp/fetch");
  });
});
