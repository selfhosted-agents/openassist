/* A new space's card is the plugins' install page, and the space is what the owner is making: with `?space` on the address the room it is drawn in is Spaces (the door lit, the way back
 * "Spaces"), not Plugins and "Add a plugin". The address the router mounts is still the install page's. */
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useStream: () => ({ counts: {}, identity: null, revisions: {}, link: { state: "live" } }),
}));

import { parentOf } from "../src/kernel/shell/BackLink";
import { roomPath, slotOf } from "../src/kernel/shell/nav";
import { Rail } from "../src/kernel/shell/Rail";
import { VIEWS } from "../src/surfaces";

const JOB = "9f3c2a4be1d84c5f8a7b6e0d1c2b3a49";

describe("the room a new space's card is drawn in", () => {
  it("is Spaces when the address says it is a space's card, and Connectors for any other install", () => {
    expect(roomPath(`/plugins/install/${JOB}`, "?space")).toBe(`/spaces/new/${JOB}`);
    expect(roomPath(`/plugins/install/${JOB}`, "?space&with=a,b")).toBe(`/spaces/new/${JOB}`);
    expect(roomPath(`/plugins/install/${JOB}`, "")).toBe(`/plugins/install/${JOB}`);
    expect(roomPath(`/plugins/install/${JOB}`, "?with=a")).toBe(`/plugins/install/${JOB}`);
    expect(roomPath(`/plugins/add`, "?space")).toBe("/plugins/add");
    expect(slotOf(roomPath(`/plugins/install/${JOB}`, "?space"), VIEWS)).toBe("spaces");
    expect(slotOf(roomPath(`/plugins/install/${JOB}`, ""), VIEWS)).toBe("plugins");
  });

  it("goes back to Spaces, not to Add a connector", () => {
    expect(parentOf(roomPath(`/plugins/install/${JOB}`, "?space"), VIEWS)).toEqual({ to: "/spaces", label: "Spaces" });
    expect(parentOf(`/plugins/install/${JOB}`, VIEWS), "a connector's install draws its own way back").toBeNull();
    expect(parentOf("/spaces/new", VIEWS)).toEqual({ to: "/spaces", label: "Spaces" });
    expect(parentOf("/spaces/work", VIEWS), "a space's own page is still a level of the list, as it was").toBeNull();
  });

  it("lights the Spaces door in the rail, and Connectors for a connector's install", () => {
    const lit = () => [...screen.getByRole("navigation", { name: "mission control views" }).querySelectorAll("[aria-current=page]")].map((el) => el.textContent);
    const first = render(<MemoryRouter initialEntries={[`/plugins/install/${JOB}?space`]}><Rail views={VIEWS} /></MemoryRouter>);
    expect(lit()).toEqual(["Spaces"]);
    first.unmount();
    render(<MemoryRouter initialEntries={[`/plugins/install/${JOB}`]}><Rail views={VIEWS} /></MemoryRouter>);
    expect(lit()).toEqual(["Connectors"]);
  });
});
