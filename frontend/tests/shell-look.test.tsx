/* The prototype's shell fixes, held: the doorway for a logo, the action colour on the one control that commits, a back link in the page's
 * sans with a chevron, and a rail whose rows sit about 33px apart. A class is how the look is drawn, so a class is what is read. */
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useStream: () => ({ counts: {}, identity: null, revisions: {}, link: { state: "live" } }),
}));

import { BackLink } from "../src/kernel/shell/BackLink";
import { Brand } from "../src/kernel/shell/Brand";
import { Rail } from "../src/kernel/shell/Rail";
import { Button } from "../src/kernel/ui/kit";
import { VIEWS } from "../src/surfaces";

const at = (path: string, ui: React.ReactNode) => render(<MemoryRouter initialEntries={[path]}>{ui}</MemoryRouter>);
const classes = (el: Element) => (el.getAttribute("class") ?? "").split(/\s+/);

describe("the logo", () => {
  it("is the Window: a rounded frame with one lit pane at rest, drawn by `.oa-mark`, beside the name in the system font", () => {
    at("/today", <Brand />);
    const link = screen.getByRole("link", { name: "OpenAssist, Today" });
    const mark = link.querySelector("svg")!;
    expect(classes(mark)).toContain("oa-mark");
    expect(mark.getAttribute("data-state")).toBe("rest");
    expect(mark.querySelector(".oa-frame")!.getAttribute("rx")).toBe("3");
    expect(mark.querySelector(".oa-pane")!.getAttribute("width")).toBe("5.5");
    expect(link.querySelectorAll("path")).toHaveLength(0);
    expect(link.textContent).toBe("OpenAssist");
  });
});

describe("the control that commits", () => {
  it("is filled in the action colour, at both sizes, and its hover stays in it", () => {
    at("/", <><Button primary>Add</Button><Button primary size="xs">Save</Button></>);
    for (const name of ["Add", "Save"]) {
      const on = classes(screen.getByRole("button", { name }));
      expect(on).toEqual(expect.arrayContaining(["bg-brand", "text-brand-ink", "hover:enabled:bg-brand-2"]));
      expect(on).not.toContain("bg-fg");
    }
  });
});

describe("the back link", () => {
  it("is sans, with a chevron and the destination", () => {
    at("/memory/note/9", <BackLink pathname="/memory/note/9" views={VIEWS} />);
    const link = screen.getByRole("link", { name: /^back to / });
    expect(classes(link)).not.toContain("font-mono");
    expect(classes(link)).toContain("text-body");
    expect(link.querySelector("svg path")!.getAttribute("d")).toBe("M14.5 5.5 8 12l6.5 6.5");
  });
});

describe("the rail", () => {
  it("sets its rows 6px inside and 1px apart, which is about 33px a row", () => {
    at("/today", <Rail views={VIEWS} />);
    const nav = screen.getByRole("navigation", { name: "mission control views" });
    expect(classes(nav)).toContain("gap-px");
    const door = screen.getByRole("link", { name: "Chat" });
    expect(classes(door)).toEqual(expect.arrayContaining(["py-1.5", "gap-2.5"]));
  });
});
