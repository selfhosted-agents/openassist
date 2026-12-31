/* The mark is decoration unless it is given a name. */
import { render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { NAMES, STATES } from "../src/kernel/lib/markstate";
import { Mark } from "../src/kernel/ui/Mark";
import { INDEX_CSS } from "./fixtures/css";

describe("Mark", () => {
  it("hides itself from assistive tech by default", () => {
    const svg = render(<Mark />).container.querySelector("svg")!;
    expect(svg.getAttribute("aria-hidden")).toBe("true");
    expect(svg.getAttribute("role")).toBeNull();
    expect(svg.getAttribute("aria-label")).toBeNull();
  });
  it("is an image with that label when given a title", () => {
    const svg = render(<Mark title="OpenAssist" />).container.querySelector("svg")!;
    expect(svg.getAttribute("role")).toBe("img");
    expect(svg.getAttribute("aria-label")).toBe("OpenAssist");
    expect(svg.getAttribute("aria-hidden")).toBeNull();
  });
});

describe("states", () => {
  describe("the mark draws one window in nine states", () => {
    it("keeps the same frame and pane in every state, and a stop form beside them for the red one", () => {
      const drawn = STATES.map((state) => {
        const { container, unmount } = render(<Mark size={22} state={state} />);
        const frame = container.querySelector(".oa-frame")!;
        const pane = container.querySelector(".oa-pane")!;
        const found = [frame.getAttribute("x"), frame.getAttribute("width"), pane.getAttribute("x"), pane.getAttribute("width"), container.querySelector(".oa-stop .oa-bar") !== null].join();
        unmount();
        return found;
      });
      expect(new Set(drawn).size).toBe(1);
    });

    it("says its state on the element, so the stylesheet can draw the difference", () => {
      expect(STATES).toHaveLength(9);
      for (const state of STATES) {
        const { container, unmount } = render(<Mark size={22} state={state} />);
        const svg = container.querySelector("svg")!;
        expect(svg.getAttribute("data-state")).toBe(state);
        expect(svg.classList.contains(`st-${state}`)).toBe(true);
        unmount();
      }
    });

    it("has nine names, none the same, for the accessible name and the Brand page", () => {
      expect(Object.keys(NAMES).sort()).toEqual([...STATES].sort());
      expect(new Set(Object.values(NAMES)).size).toBe(9);
    });

    it("thickens the stroke as the mark shrinks", () => {
      const stroke = (size: number) => {
        const { container, unmount } = render(<Mark size={size} />);
        const w = container.querySelector(".oa-frame")!.getAttribute("stroke-width");
        unmount();
        return Number(w);
      };
      expect(stroke(16)).toBeGreaterThan(stroke(24));
      expect(stroke(24)).toBeGreaterThan(stroke(96));
    });

    it("steps the working pane one quarter for each tool call, clockwise from the upper right", () => {
      const at = (beat: number) => {
        const { container, unmount } = render(<Mark state="working" beat={beat} />);
        const style = container.querySelector("svg")!.getAttribute("style");
        unmount();
        return style;
      };
      expect(at(0)).toContain("--wy: -5.5px");
      expect(new Set([0, 1, 2, 3].map(at)).size).toBe(4);
      expect(at(4)).toBe(at(0));
    });
  });
});

describe("the still poses", () => {
  /* Under reduced motion every animation is off, so what is left is where the pane sits, how it is drawn and its colour. Each state's pose is read off the stylesheet's own rules,
     computed for the mark's parts: nine states must give nine different poses, or a state is told apart by motion alone. */
  beforeEach(() => {
    document.head.insertAdjacentHTML("beforeend", `<style id="mark-css">${INDEX_CSS}</style>`);
    document.documentElement.dataset.motion = "reduced";
  });
  afterEach(() => {
    document.getElementById("mark-css")?.remove();
    delete document.documentElement.dataset.motion;
  });

  const pose = (state: (typeof STATES)[number]): string => {
    const { container, unmount } = render(<Mark size={22} state={state} />);
    const read = (selector: string, props: string[]) => {
      const style = getComputedStyle(container.querySelector(selector)!);
      return props.map((name) => `${name}=${style.getPropertyValue(name)}`).join(";");
    };
    const found = [
      read(".oa-pane", ["transform", "fill", "stroke", "stroke-width", "animation-name"]),
      read(".oa-frame", ["stroke", "stroke-dasharray", "animation-name"]),
      read(".oa-stop", ["display"]), read(".oa-nm", ["display"]),
    ].join("|");
    unmount();
    return found;
  };

  it("are nine, and no two alike", () => {
    expect(new Set(STATES.map(pose)).size).toBe(9);
  });

  it("move nothing: no state has an animation under the motion setting", () => {
    for (const state of STATES) expect(pose(state), state).not.toMatch(/animation-name=(?!none)[a-zA-Z]/);
  });
});
