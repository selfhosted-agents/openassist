/* The install card of a space made from each template the build ships, as the server really files it (`tests/fixtures/wire/space-cards.json`, written from the shipped templates and
 * held to a fresh run by `tests/spaces/test_card_fixture.py`): its Space section reads as a person's words, not as the manifest. A card once showed block ids in mono with machine
 * sentences, watch rules as raw calls, suggested plugins as `checked:` strings, and, on the phone, the keyboard hint. The exact reads stay on the card, one fold down. */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import type { PluginCard } from "../src/contract/wire";
import InstallPage from "../src/surfaces/plugins/InstallPage";
import cards from "./fixtures/wire/space-cards.json";
import { JOB, serve } from "./fixtures/plugincard";

const REAL = cards as unknown as Record<string, PluginCard>;
const TEMPLATES = Object.keys(REAL);

const open = () => render(<MemoryRouter initialEntries={[`/plugins/install/${JOB}`]}><Routes><Route path="/plugins/install/:key" element={<InstallPage />} /></Routes></MemoryRouter>);
/** What the page shows: the text of the card with every closed fold's content (`hidden`) left out. */
const visibleText = (): string => {
  const copy = document.body.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("[hidden]").forEach((el) => el.remove());
  return copy.textContent ?? "";
};
const MACHINE = /checked:|registry:|package:|the files-|the chats of this space|the memory of this space|the tasks of this space|and shows nothing yet|table of |list of |stats of |status of |get_events|search_gmail|\{"/;

beforeEach(() => { mocks.api.mockReset(); });

describe("the Space section of a real template's card", () => {
  for (const id of TEMPLATES) {
    const space = REAL[id]!.space!;
    it(`${id}: names each widget and says where it comes from, with nothing of the manifest's spelling`, async () => {
      serve(mocks.api, { plugin: REAL[id]! });
      open();
      await screen.findByRole("heading", { name: space.title });
      const text = visibleText();
      expect(text).not.toMatch(MACHINE);
      expect(text).not.toMatch(/ memory area/);
      /* A widget that waits on a plugin the build does not have is not listed: what is not built is not shown. */
      const built = space.blocks.filter((b) => !b.waits);
      if (built.length) expect(within(screen.getByRole("list", { name: "widgets" })).getAllByRole("listitem")).toHaveLength(built.length);
      expect(text).not.toMatch(/waits on/);
    });

    it(`${id}: keeps every exact read one tap down, whole`, async () => {
      serve(mocks.api, { plugin: REAL[id]! });
      open();
      await screen.findByRole("heading", { name: space.title });
      if (!space.watch.length) { expect(screen.queryByRole("button", { name: /^The exact read/ })).toBeNull(); return; }
      fireEvent.click(screen.getByRole("button", { name: /^The exact reads? · / }));
      const lines = within(screen.getByRole("list", { name: "exact reads" })).getAllByRole("listitem").map((li) => li.textContent);
      expect(lines).toEqual(space.watch.map((w) => `${w.plugin} ${w.tool}${Object.keys(w.args).length ? ` ${JSON.stringify(w.args)}` : ""} · every ${w.every}`));
    });
  }

  it("says the suggested connectors by name, a registry connector by the last part of its name", async () => {
    /* No shipped template suggests a registry plugin, so the real Work card is given one the way a package's space may carry it. */
    const card = REAL.work!;
    serve(mocks.api, { plugin: { ...card, space: { ...card.space!, plugins: [...card.space!.plugins, "registry:io.github.grafana/mcp-grafana"] } } });
    open();
    await screen.findByRole("heading", { name: card.space!.title });
    const named = within(screen.getByRole("list", { name: "suggested connectors" })).getAllByRole("listitem").map((li) => li.textContent);
    expect(named).toContain("Grafana");
    expect(named).toContain("GitHub");
    expect(named.some((n) => n?.includes(":"))).toBe(false);
  });
});

describe("the keys beside Install", () => {
  it("are drawn out of a touch screen and a phone-wide window, where there is no keyboard to press them on", async () => {
    serve(mocks.api, { plugin: REAL.work! });
    open();
    await screen.findByRole("heading", { name: REAL.work!.space!.title });
    const keys = document.querySelector("[data-keys]")!;
    expect(keys.textContent).toBe("Y creates · N cancel");
    expect(keys.className).toContain("pointer-coarse:hidden");
    expect(keys.className).toContain("max-nav:hidden");
  });
});
