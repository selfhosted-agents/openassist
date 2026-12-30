/* What the shell reads of the spaces (`kernel/lib/spaces.ts`): the one list the rail, the phone's lists and ⌘K draw from, with the name the owner gave a space (the
 * server merges it into the row), read again when Customize says it changed a name; and the page's way back, which a space and its tabs do not draw (the rail names
 * where you are) and New space does. Synthetic spaces. */
import { act, cleanup, render, renderHook, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import type { SpaceRow } from "../src/contract/wire";
import { parentOf } from "../src/kernel/shell/BackLink";
import { spaceIcon, spacesChanged, useSpaces } from "../src/kernel/lib/spaces";
import { VIEWS } from "../src/surfaces";

const row = (name: string, title: string): SpaceRow => ({
  name, title, manifest_title: name, icon: "server", hue: null, template: null, plugins: [], asks: [], memory: { area: name }, layout: { hide: [], title: null },
  chats: 0, source: `checked:${name}`, installed_at: 1,
});

beforeEach(() => { mocks.api.mockReset(); });

function Names() {
  const { rows, error } = useSpaces();
  return <p data-testid="names">{error ?? rows?.map((r) => r.title).join(" | ") ?? "reading"}</p>;
}
const serve = (rows: SpaceRow[]) => mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/spaces" ? rows : undefined));

describe("the shell naming a space", () => {
  it("names each space as the server's list does: the owner's name where they gave one, else the manifest's", async () => {
    serve([row("homelab", "Rack"), row("work", "Work")]);
    render(<Names />);
    await waitFor(() => expect(screen.getByTestId("names").textContent).toBe("Rack | Work"));
  });

  it("says a list that could not be read, and never a shorter one", async () => {
    mocks.api.mockRejectedValue(new Error("the spaces could not be read"));
    render(<Names />);
    await waitFor(() => expect(screen.getByTestId("names").textContent).toBe("the spaces could not be read"));
  });

  it("says a list that is not a list", async () => {
    mocks.api.mockResolvedValue({ spaces: [] });
    render(<Names />);
    await waitFor(() => expect(screen.getByTestId("names").textContent).toBe("the answer was not a list of spaces"));
  });

  it("reads again when Customize says it changed a name, without a reload", async () => {
    serve([row("homelab", "Homelab")]);
    render(<Names />);
    await waitFor(() => expect(screen.getByTestId("names").textContent).toBe("Homelab"));
    serve([row("homelab", "Rack")]);
    act(() => spacesChanged());
    await waitFor(() => expect(screen.getByTestId("names").textContent).toBe("Rack"));
  });
});

describe("the shell's list of spaces", () => {
  it("keeps its identity across renders, since ⌘K's command source is registered on it and a new array each render re-registers the palette", async () => {
    serve([row("homelab", "Rack")]);
    const { result, rerender } = renderHook(() => useSpaces());
    await waitFor(() => expect(result.current.rows?.[0]?.title).toBe("Rack"));
    const first = result.current.rows;
    for (let n = 0; n < 5; n += 1) rerender();
    expect(result.current.rows).toBe(first);
    // And an empty list is one empty list, not a new one each time.
    cleanup();
    serve([]);
    const none = renderHook(() => useSpaces());
    await waitFor(() => expect(none.result.current.rows).toEqual([]));
    const empty = none.result.current.rows;
    none.rerender();
    expect(none.result.current.rows).toBe(empty);
  });
});

describe("the glyph a space is drawn with", () => {
  it("is one of the set the manifest may name, and the group's own for any other word", () => {
    expect(spaceIcon("server")).toBe("homelab");
    expect(spaceIcon("laptop")).toBe("laptop");
    expect(spaceIcon("settings")).toBe("sliders");
    for (const other of ["../x", "constructor", "", "toString"]) expect(spaceIcon(other)).toBe("spaces");
  });
});

describe("the way back from a space", () => {
  it("is none from a space or its tabs: the rail names where you are, and its heading is the index", () => {
    for (const path of ["/spaces/homelab", "/spaces/homelab/plugins", "/spaces/homelab/chats", "/spaces/homelab/memory", "/spaces"]) expect([path, parentOf(path, VIEWS)]).toEqual([path, null]);
  });

  it("is the index from New space, which is a level below it and no row of the rail", () => {
    expect(parentOf("/spaces/new", VIEWS)).toEqual({ to: "/spaces", label: "Spaces" });
  });

  it("is still the door's for a page two levels down in a door that is not a list of rows", () => {
    expect(parentOf("/plugins/filesystem", VIEWS)).toEqual({ to: "/plugins", label: "Connectors" });
    /* An install's page draws its own way back (to the Marketplace for an add, the plugin for an update): the shell draws none over it. */
    expect(parentOf("/plugins/install/abc", VIEWS)).toBeNull();
  });
});
