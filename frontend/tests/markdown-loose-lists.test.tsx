/* A list whose items are set apart by blank lines is still one list: a model writing "1.", blank, "2.", blank, "3." must not read "1. 1. 1.". A list that is cut by
 * other text carries on from the number the owner wrote, not from 1. */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Markdown, plainText } from "../src/kernel/ui/Markdown";

const lists = (source: string, tag: "ol" | "ul") => Array.from(render(<Markdown source={source} />).container.querySelectorAll(tag));

describe("a loose numbered list", () => {
  it("is one list when blank lines stand between its items", () => {
    const found = lists("1. First\n\n2. Second\n\n3. Third", "ol");
    expect(found).toHaveLength(1);
    expect(Array.from(found[0]!.querySelectorAll("li")).map((li) => li.textContent)).toEqual(["First", "Second", "Third"]);
  });

  it("starts from the number it was written with", () => {
    expect(lists("3. Third\n4. Fourth", "ol")[0]!.getAttribute("start")).toBe("3");
  });

  it("leaves a list that starts at 1 without a start", () => {
    expect(lists("1. One\n2. Two", "ol")[0]!.hasAttribute("start")).toBe(false);
  });

  it("carries on from the next number after text that cut it", () => {
    const found = lists("1. One\n\nA sentence between.\n\n2. Two", "ol");
    expect(found).toHaveLength(2);
    expect(found[1]!.getAttribute("start")).toBe("2");
  });

  it("never draws a number that is not one it can count from", () => {
    expect(lists("99999999999999999999. Huge", "ol")[0]!.hasAttribute("start")).toBe(false);
  });

  it("does not run a numbered list into a bulleted one across a blank line", () => {
    const view = render(<Markdown source={"1. One\n\n- Bullet"} />);
    expect(view.container.querySelectorAll("ol")).toHaveLength(1);
    expect(view.container.querySelectorAll("ul")).toHaveLength(1);
  });

  it("does not take a trailing blank line for another item", () => {
    expect(lists("1. One\n\n", "ol")).toHaveLength(1);
  });
});

describe("a loose bulleted list", () => {
  it("is one list when blank lines stand between its items", () => {
    const found = lists("- a\n\n- b\n\n- c", "ul");
    expect(found).toHaveLength(1);
    expect(found[0]!.querySelectorAll("li")).toHaveLength(3);
  });
});

describe("a nested list", () => {
  it("nests items indented under an item, as a model groups tools by connector, and never draws the marker as text", () => {
    const view = render(<Markdown source={[
      "- **Files** (14 tools) — read and write",
      "  - Available: list_directory, search_files",
      "- **GitHub** (46 tools)",
      "    - Available: get_commit",
      "",
      "1. Step one",
      "   more of step one",
      "   - detail",
      "     - deeper",
      "2. Step two",
    ].join("\n")} />).container;
    expect(view.textContent).not.toMatch(/- Available/);
    const top = view.querySelector("ul")!;
    expect(Array.from(top.children).map((li) => li.querySelector("ul > li")?.textContent)).toEqual(
      ["Available: list_directory, search_files", "Available: get_commit"]);
    const steps = view.querySelector("ol")!;
    expect(steps.children).toHaveLength(2);
    expect(steps.querySelector("li")!.firstChild?.textContent).toBe("Step one more of step one");
    expect(steps.querySelector("li > ul > li > ul > li")?.textContent).toBe("deeper");
    /* A line indented ten thousand columns deep nests no deeper than the cap, and draws. */
    const deep = render(<Markdown source={Array.from({ length: 40 }, (_, n) => `${" ".repeat(n * 2)}- level ${n}`).join("\n")} />).container;
    expect(deep.querySelectorAll("ul").length).toBeLessThanOrEqual(8);
    expect(deep.textContent).toContain("level 39");
  });

  it("draws a table written straight under an item's words, or a paragraph's, as a table and never as raw pipes", () => {
    const view = render(<Markdown source={[
      "1. **Option A**",
      "   | Metric | Value |",
      "   |---|---|",
      "   | cost | $5 |",
      "",
      "The totals:",
      "| Item | Cost |",
      "|---|---|",
      "| disk | $9 |",
    ].join("\n")} />).container;
    expect(view.textContent).not.toContain("|");
    const item = view.querySelector("ol > li")!;
    expect(item.firstChild?.textContent).toBe("Option A");
    expect(Array.from(item.querySelectorAll("td")).map((td) => td.textContent)).toEqual(["cost", "$5"]);
    expect(view.querySelector("p")?.textContent).toBe("The totals:");
    expect(view.querySelectorAll("table")).toHaveLength(2);
  });
});

describe("breaks", () => {
  const POEM = "The kettle hums a patient tune,\nthe window holds a paler moon.\n\nWe wait, and waiting, learn to stay.";

  describe("a chat answer's lines", () => {
    it("keep their breaks inside a paragraph with breaks, and join without", () => {
      const kept = render(<Markdown source={POEM} breaks />).container.querySelectorAll("p");
      expect(kept).toHaveLength(2);
      expect(kept[0]!.textContent).toBe("The kettle hums a patient tune,\nthe window holds a paler moon.");
      expect(kept[0]!.className).toContain("whitespace-pre-line");
      const joined = render(<Markdown source={POEM} />).container.querySelector("p");
      expect(joined!.textContent).toBe("The kettle hums a patient tune, the window holds a paler moon.");
    });

    it("draw bold code as code inside bold", () => {
      const { container } = render(<Markdown source={"1. **`sleep 4; date`** ✓ done"} />);
      const code = container.querySelector("strong code");
      expect(code?.textContent).toBe("sleep 4; date");
      expect(container.textContent).not.toContain("`");
    });

    it("read as plain words in a one-line preview", () => {
      expect(plainText("**System Information** [8]")).toBe("System Information");
      expect(plainText("## Ran `uname -a` on [the box](https://example.com) [Source 3]")).toBe("Ran uname -a on the box");
      expect(plainText("items[1] stays")).toBe("items[1] stays");
      expect(plainText("1. Reply to Robin")).toBe("Reply to Robin");
      expect(plainText("1985. A good year")).toBe("1985. A good year");
    });
  });
});

describe("list after label", () => {
  describe("a list right after a bold label line", () => {
    it("renders the label and the list as separate blocks, not one run-on paragraph", () => {
      render(<Markdown source={"**Pros:**\n* fast\n* cheap"} />);
      expect(screen.getByText("Pros:", { selector: "strong" })).toBeTruthy();
      const items = screen.getAllByRole("listitem");
      expect(items).toHaveLength(2);
      expect(items.map((li) => li.textContent)).toEqual(["fast", "cheap"]);
    });
  });
});

describe("snake case", () => {
  const drawn = (source: string) => {
    const { container } = render(<Markdown source={source} />);
    return { text: container.textContent, italics: [...container.querySelectorAll("em")].map((e) => e.textContent) };
  };

  describe("underscores inside a name", () => {
    it.each([
      "Output of read_text_file from the filesystem connector.",
      "It called mcp__filesystem__read_text_file with a path.",
      "Set MAX_RETRY_COUNT_PER_HOST to 3, or snake_case_name_here.",
      "my_var_ and _my_var and my_var_x_",
    ])("%s is the text as written", (source) => {
      const out = drawn(source);
      expect(out.text).toBe(source);
      expect(out.italics).toEqual([]);
    });

    it("is still italics at a word's edge", () => {
      expect(drawn("This is _very_ plain, and so is (_this_).")).toEqual({ text: "This is very plain, and so is (this).", italics: ["very", "this"] });
      expect(drawn("_whole line_")).toEqual({ text: "whole line", italics: ["whole line"] });
    });

    it.each(["Keep 5*3 and 4*2 separate", "logs/*.log and tmp/*.bak", "*.log and *.bak", "*.log,*.bak", "2 * 3 * 4", "x**2 + y**2", "f(*args, **kwargs) and g(*args)"])(
      "keeps the stars of a sum, a file pattern or code: %s", (said) => {
        expect(drawn(said)).toEqual({ text: said, italics: [] });
        expect(plainText(said)).toBe(said);
      });

    it("still reads stars at a word's edge, and a bold start of a word", () => {
      expect(drawn("This is *very* plain, (*this*) *too*.")).toEqual({ text: "This is very plain, (this) too.", italics: ["very", "this", "too"] });
      expect(plainText("**S**un, **Note:** *go*")).toBe("Sun, Note: go");
    });

    it("keeps a name beside real italics", () => {
      expect(drawn("_Run_ read_text_file now").italics).toEqual(["Run"]);
      expect(drawn("_Run_ read_text_file now").text).toBe("Run read_text_file now");
    });
  });
});
