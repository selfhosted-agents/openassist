/* `/brand`: the Window mark, its nine states and the five safety colours. It reads and writes nothing and has nothing to choose between (no switcher), so what is tested is what is said. */
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { STATES } from "../src/kernel/lib/markstate";
import BrandPage from "../src/surfaces/brand/Brand";

describe("the Brand page", () => {
  it("shows the mark in its nine states, each by name, and the five colours by what each one means", () => {
    render(<MemoryRouter><BrandPage /></MemoryRouter>);
    const states = within(screen.getByRole("list", { name: "the nine states" })).getAllByRole("listitem");
    expect(states.map((s) => s.querySelector("b")?.textContent)).toEqual(
      ["At rest", "Heard you", "Thinking", "Working", "Waiting on you", "Done", "Noted", "Refused or stopped", "Offline"]);
    expect(states.map((s) => s.querySelector("svg")?.getAttribute("data-state"))).toEqual(STATES);
    const colours = within(screen.getByRole("list", { name: "the five colours" })).getAllByRole("listitem");
    expect(colours.map((c) => c.querySelector("b")?.textContent)).toEqual(["Blue", "Green", "Amber", "Red", "Grey"]);
  });

  it("has no switcher: nothing to choose between, and no 'chosen' mark", () => {
    render(<MemoryRouter><BrandPage /></MemoryRouter>);
    expect(screen.queryByText("Chosen")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByRole("radio")).toBeNull();
  });

  it("draws its wordmark as a picture and not as a second link home (the rail's brand is the one way to Today), in the system font", () => {
    render(<MemoryRouter><BrandPage /></MemoryRouter>);
    expect(screen.queryByRole("link", { name: "OpenAssist, Today" })).toBeNull();
    const word = screen.getByRole("img", { name: "OpenAssist" });
    expect(word.textContent).toBe("OpenAssist");
    expect(word.querySelector("svg path")).toBeNull();
  });
});
