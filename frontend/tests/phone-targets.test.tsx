/* EVERY TAP TARGET IS 44px ON A PHONE. jsdom lays nothing out, so a class is what is read: the element's own box must be the 44, not a pseudo-element
 * around a smaller one. The real sizes are measured at 390 in a browser. */
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useStream: () => ({ counts: {}, identity: null, revisions: {} }),
}));

import { BackLink } from "../src/kernel/shell/BackLink";
import { TopBar } from "../src/kernel/shell/PhoneBars";
import { Field, Toggle } from "../src/kernel/ui/Field";
import { Fold } from "../src/kernel/ui/kit";
import { ChatGroup } from "../src/surfaces/chat/ChatGroup";
import { Steps } from "../src/surfaces/chat/Steps";
import { VIEWS } from "../src/surfaces";

const classes = (el: Element) => (el.getAttribute("class") ?? "").split(/\s+/);

describe("the phone's top bar", () => {
  it("draws each icon as a 44px box pulled in by 5px, so the bar keeps its 55 and the finger still lands", () => {
    render(<MemoryRouter><TopBar /></MemoryRouter>);
    for (const name of ["Search pages and commands"]) {
      const c = classes(screen.getByRole("button", { name }));
      expect(c, String(name)).toEqual(expect.arrayContaining(["h-11!", "w-11!", "-m-[5px]"]));
      expect(c, `${String(name)} is not a 34px box with a hit area drawn around it`).not.toContain("h-[34px]!");
    }
  });
});

describe("the back crumb", () => {
  it("is a 44px target on a phone, with its margins pulled in so the title does not move", () => {
    render(<MemoryRouter initialEntries={["/memory/note/9"]}><BackLink pathname="/memory/note/9" views={VIEWS} /></MemoryRouter>);
    expect(classes(screen.getByRole("link", { name: /^back to / }))).toEqual(expect.arrayContaining(["max-nav:min-h-11", "max-nav:-mt-3", "max-nav:-mb-0.5"]));
  });
});

describe("the Chats pane's group headings", () => {
  it("fold with a button that is itself 44px high on a phone, not a 12px chevron in a 44px row", () => {
    render(<ChatGroup name="Pinned" shut={false} onToggle={() => {}} count={2}><p>row</p></ChatGroup>);
    const toggle = screen.getByRole("button", { name: /Pinned/ });
    expect(classes(toggle), "it stretches to the 44px row").toContain("self-stretch");
    expect(classes(toggle.parentElement!)).toEqual(expect.arrayContaining(["max-nav:min-h-11", "pointer-coarse:min-h-11"]));
  });
});

describe("the phone's brand link and switches", () => {
  it("the brand link in the top bar is a 44px box with its margins pulled in, so the bar is still 55 high", () => {
    render(<MemoryRouter><TopBar /></MemoryRouter>);
    expect(classes(screen.getByRole("link", { name: "OpenAssist, Today" }))).toEqual(expect.arrayContaining(["max-nav:min-h-11", "max-nav:-my-2.5"]));
  });
});

describe("folds and links that are controls", () => {
  it("a fold's toggle and the page reader's select are 44px on a phone", () => {
    render(<Fold label="What you changed · 5"><p>x</p></Fold>);
    expect(classes(screen.getByRole("button", { name: /What you changed/ }))).toEqual(expect.arrayContaining(["max-nav:min-h-11", "max-nav:items-center"]));
    cleanup();
    render(<Field as="select" label="page reader" labelHidden value="a" onChange={() => {}}><option value="a">A</option></Field>);
    expect(classes(screen.getByLabelText("page reader"))).toContain("max-nav:min-h-11");
  });
});

describe("the switch", () => {
  it("is a 44px box on a phone with its margins pulled in, so a row of switches keeps its height", () => {
    render(<Toggle label="Weekly on" labelHidden checked onChange={() => {}} />);
    expect(classes(screen.getByRole("switch"))).toEqual(expect.arrayContaining(["max-nav:min-h-11", "max-nav:-my-2"]));
  });
});

describe("the chat's tools fold", () => {
  it("is a 44px box on a phone with its margins pulled in, so the line keeps its 19px and the fold does not look bigger", () => {
    render(<Steps calls={[{ outcome: "ran", tool: "get_events", allowed: 1, status: "ok" }]} ms={14600} />);
    const fold = classes(screen.getByRole("button", { name: /Used 1 tool/ }));
    expect(fold).toEqual(expect.arrayContaining(["max-nav:min-h-11", "max-nav:-my-3"]));
  });
});

