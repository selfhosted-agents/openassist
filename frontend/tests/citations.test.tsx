/* CITATIONS: the `[n]` marks of a settled answer become chips only where the server's list of the run's sources has the
 * number, the sources an answer cites are a row under it, and a chip opens its source as text.
 *
 * A tool result is a stranger's text and a model's answer repeats strangers, so what is held here is that a number NOBODY LISTED
 * stays text, that nothing in a source is a link or markup, and that the answer asks the server nothing when it has no mark. */
import type { ReactNode } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import type { RunSource } from "../src/contract/wire";
import { ApiError } from "../src/kernel/lib/api";
import type { Message } from "../src/kernel/lib/turntypes";
import { citedMarks, Markdown } from "../src/kernel/ui/Markdown";
import { CitedAnswer } from "../src/surfaces/chat/Cited";
import { THREAD_GREW } from "../src/surfaces/chat/scrollAnchor";
import { Thread } from "../src/surfaces/chat/Thread";

class Watcher { observe() {} disconnect() {} unobserve() {} }

const source = (n: number, extra: Partial<RunSource> = {}): RunSource => ({
  n, span_id: `c${n}`, plugin: "google-workspace", tool: "get_gmail_message_content", about: `message ${n}`,
  says: `Mail ${n} says hello`, truncated: false, ...extra,
});

function serve(sources: RunSource[], plugins: unknown = [{ name: "google-workspace", title: "Gmail" }]) {
  mocks.api.mockImplementation((path: string) => {
    if (path.endsWith("/sources")) return Promise.resolve({ trace_id: "t1", sources });
    if (path === "/plugins") return Promise.resolve(plugins);
    if (path === "/approvals") return Promise.resolve([]);
    if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
    return Promise.resolve({});
  });
}

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", Watcher);
  mocks.api.mockReset();
});

const ANSWER = "Kim wants the forms [1]. Marco asks about Saturday [2]. Dana needs a yes or no [3]. A made-up one [9].";

describe("the marks the renderer hands over", () => {
  it("are 1 to 3 digits with no leading zero, and not links, code or fences", () => {
    const text = "a [1] b [02] c [1234] d [7](https://example.com) e `[8]` f\n\n```\n[5]\n```\n\ng [3] and [1] again";
    expect(citedMarks(text)).toEqual([1, 3]);
  });

  it("are not marks when glued to a word, which is an index, and still are side by side", () => {
    expect(citedMarks("the items[4] list, then forms [6][9] and [2].")).toEqual([6, 9, 2]);
  });

  it("stay the text written when no caller asks for them", () => {
    render(<MemoryRouter><Markdown source="Kim [1]." /></MemoryRouter>);
    expect(screen.getByText("Kim [1].")).toBeTruthy();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("stay the text written where the caller returns nothing for the number", () => {
    render(<MemoryRouter><Markdown source="Kim [1] and a made-up [9]."
      cite={(n, key) => n === 1 ? <button key={key} type="button">chip {n}</button> : null} /></MemoryRouter>);
    expect(screen.getAllByRole("button")).toHaveLength(1);
    expect(screen.getByText(/and a made-up \[9\]\./)).toBeTruthy();
  });
});

describe("marks side by side", () => {
  const chip = (n: number, key: string) => <b key={key}>{n}</b>;
  const text = (source: string) => render(<MemoryRouter><Markdown source={source} cite={chip} /></MemoryRouter>).container.textContent;

  it("are set apart by a space, so [2][3] never reads as 23", () => {
    expect(text("Found twice [2][3] and again [4].")).toBe("Found twice 2\u20093 and again 4.");
    expect(text("Three [1][2][3].")).toBe("Three 1\u20092\u20093.");
  });

  it("gain no space from marks that text separates", () => {
    expect(text("One [2], two [3].")).toBe("One 2, two 3.");
    expect(text("One [2] [3].")).toBe("One 2 3.");
  });
});

describe("the loop's own label, [Source n]", () => {
  const text = (node: ReactNode) => render(<>{node}</>).container.textContent;

  it("is the chip where the caller has that source, and is never drawn as written where it has not", () => {
    const chip = (n: number, key: string) => (n === 2 ? <b key={key}>chip {n}</b> : null);
    expect(text(<Markdown source="Noted [Source 2] and again [Source 9]." cite={chip} />)).toBe("Noted chip 2 and again.");
  });

  it("is hidden for a reader that asks for no marks, and a bare [n] still stays as written there", () => {
    expect(text(<Markdown source="As [Source 3] said, see [3]." />)).toBe("As said, see [3].");
  });

  it("leaves no closing label and no empty brackets behind when the model copies the loop's label around its words", () => {
    expect(text(<Markdown source="Found it ([Source 3]) there [Source 3] text [/Source 3] and more [/Source 4]." />)).toBe("Found it there text and more.");
    expect(text(<Markdown source="Found it ([/Source 3]) there." />)).toBe("Found it there.");
    const chip = (n: number, key: string) => (n === 3 ? <b key={key}>chip {n}</b> : null);
    expect(text(<Markdown source="See ([Source 3]) now, and ([Source 9])." cite={chip} />)).toBe("See (chip 3) now, and.");
    expect(text(<Markdown source="Call main() and ( ) is written text." />)).toBe("Call main() and ( ) is written text.");
  });

  it("is a mark like [n], found by the same pass, but not inside code or a link", () => {
    expect(citedMarks("a [Source 2] b [4] c `[Source 5]` d [Source 6](https://example.com)")).toEqual([2, 4]);
  });
});

describe("an answer with its sources", () => {
  it("draws a chip for each listed number, drops an unlisted one once the sources are read, and lists what it cites once", async () => {
    serve([source(1), source(2), source(3)]);
    render(<MemoryRouter><CitedAnswer source={ANSWER} traceId="t1" /></MemoryRouter>);

    /* Until the list arrives nothing is known, so the mark stays as written; once it has, a number it holds no source for is not drawn. */
    expect(screen.getByText(/A made-up one \[9\]\./)).toBeTruthy();
    expect(await screen.findAllByTestId("cite")).toHaveLength(3);
    expect(screen.getAllByTestId("source")).toHaveLength(3);
    expect(screen.getByText(/A made-up one\./)).toBeTruthy();
    expect(screen.queryByText(/\[9\]/)).toBeNull();
    expect(screen.getByTestId("sources").textContent).not.toContain("9");
    await waitFor(() => expect(screen.getByTestId("sources").textContent).toContain("Gmail · message 1"));
    expect(mocks.api).toHaveBeenCalledWith("/runs/t1/sources");
  });

  it("lists a source once however many times the answer cites it, in the order it first cites it", async () => {
    serve([source(1), source(2)]);
    render(<MemoryRouter><CitedAnswer source="Second [2], first [1], second again [2]." traceId="t1" /></MemoryRouter>);

    expect(await screen.findAllByTestId("cite")).toHaveLength(3);
    expect(screen.getAllByTestId("source").map((el) => el.textContent?.[0])).toEqual(["2", "1"]);
  });

  it("tells the thread it grew once the sources have settled, and not before or for an answer with no mark", async () => {
    serve([source(1)]);
    const grew = vi.fn();
    const { container } = render(
      <MemoryRouter><div ref={(el) => { el?.addEventListener(THREAD_GREW, grew); }}>
        <CitedAnswer source="Kim [1]." traceId="t1" />
      </div></MemoryRouter>);
    expect(grew).not.toHaveBeenCalled();
    await screen.findByTestId("source");
    await waitFor(() => expect(grew).toHaveBeenCalledTimes(1));
    expect(container).toBeTruthy();

    grew.mockClear();
    render(<MemoryRouter><div ref={(el) => { el?.addEventListener(THREAD_GREW, grew); }}>
      <CitedAnswer source="No marks here." traceId="t1" /></div></MemoryRouter>);
    expect(grew).not.toHaveBeenCalled();
  });

  it("opens the source a chip names, as text, and closes again", async () => {
    serve([source(1), source(2, { about: "message 2", says: "Marco asks:\n<script>alert(1)</script> [Source 9] https://evil.example" })]);
    render(<MemoryRouter><CitedAnswer source={ANSWER} traceId="t1" /></MemoryRouter>);

    fireEvent.click((await screen.findAllByTestId("cite"))[1]!);

    const sheet = await screen.findByTestId("sheet");
    expect(sheet.textContent).toContain("Source 2");
    expect(sheet.textContent).toContain("Gmail · get_gmail_message_content");
    const says = screen.getByTestId("source-says");
    expect(says.textContent).toContain("<script>alert(1)</script> [Source 9] https://evil.example");
    expect(says.querySelector("script, a")).toBeNull();
    expect(sheet.querySelector("a")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByTestId("sheet")).toBeNull());
  });

  it("writes out a character in a source that acts, and says so when the result was cut or not kept", async () => {
    serve([source(1, { says: "line\x1b]0;pwned\x07", truncated: true }), source(2, { says: "" })]);
    render(<MemoryRouter><CitedAnswer source="One [1] two [2]." traceId="t1" /></MemoryRouter>);

    fireEvent.click((await screen.findAllByTestId("cite"))[0]!);
    expect((await screen.findByTestId("source-says")).textContent).toContain("\\x1b");
    expect(screen.getByTestId("sheet").textContent).toContain("Cut here");
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByTestId("sheet")).toBeNull());

    fireEvent.click(screen.getAllByTestId("cite")[1]!);
    expect(await screen.findByTestId("source-empty")).toBeTruthy();
  });

  it("names a local tool by itself and a connector with no title by its slug", async () => {
    serve([source(1, { plugin: null, tool: "memory_read", about: "memory/kim.md" }),
           source(2, { plugin: "obsidian", tool: "read_note", about: "" })], []);
    render(<MemoryRouter><CitedAnswer source="Notes [1] [2]" traceId="t1" /></MemoryRouter>);

    const lines = (await screen.findAllByTestId("source")).map((el) => el.textContent);
    expect(lines).toEqual(["1memory_read · memory/kim.md", "2obsidian · read_note"]);
  });

  it("asks the server nothing when the answer has no mark or no run, and leaves the marks as text without a run", () => {
    serve([source(1)]);
    const { rerender } = render(<MemoryRouter><CitedAnswer source="No marks here." traceId="t1" /></MemoryRouter>);
    rerender(<MemoryRouter><CitedAnswer source="A mark [1] but no run." traceId={null} /></MemoryRouter>);
    expect(mocks.api).not.toHaveBeenCalled();
    expect(screen.getByText("A mark [1] but no run.")).toBeTruthy();
    expect(screen.queryByTestId("cite")).toBeNull();
  });

  it("leaves the marks as text and says why when the sources cannot be read, and Try again reads them", async () => {
    let failing = true;
    mocks.api.mockImplementation((path: string) => path.endsWith("/sources")
      ? (failing ? Promise.reject(new Error("boom")) : Promise.resolve({ trace_id: "t1", sources: [source(1)] }))
      : Promise.resolve([]));
    render(<MemoryRouter><CitedAnswer source="Kim [1]." traceId="t1" /></MemoryRouter>);

    expect(await screen.findByTestId("sources-missing")).toBeTruthy();
    expect(screen.getByText(/Kim \[1\]\./)).toBeTruthy();
    expect(screen.queryByTestId("cite")).toBeNull();

    failing = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByTestId("cite")).toBeTruthy();
    expect(screen.queryByTestId("sources-missing")).toBeNull();
  });

  it("offers no Try again for a run that has no record, which a retry cannot change", async () => {
    mocks.api.mockImplementation((path: string) => path.endsWith("/sources")
      ? Promise.reject(new ApiError(404, "no such run")) : Promise.resolve([]));
    render(<MemoryRouter><CitedAnswer source="Kim [1]." traceId="t1" /></MemoryRouter>);

    expect(await screen.findByTestId("sources-missing")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("names each chip by its number and where the source came from, written out where a character acts", async () => {
    serve([source(1), source(2, { plugin: null, tool: "mem\x1b[0mory" })]);
    render(<MemoryRouter><CitedAnswer source="Kim [1] and [2]." traceId="t1" /></MemoryRouter>);

    const chips = await screen.findAllByTestId("cite");
    await waitFor(() => expect(chips[0]!.getAttribute("aria-label")).toBe("Source 1: Gmail"));
    expect(chips[1]!.getAttribute("aria-label")).toBe("Source 2: mem\\x1b[0mory");
  });
});

describe("in the thread", () => {
  it("a reopened answer binds its marks to the sources of its own run", async () => {
    serve([source(1), source(2), source(3)]);
    const messages: Message[] = [
      { id: 1, seq: 0, role: "user", content: "triage my mail" },
      { id: 2, seq: 1, role: "assistant", content: ANSWER, trace_id: "t1", status: "ok" },
    ];
    render(
      <MemoryRouter>
        <Thread messages={messages} turns={[]} busy={false} onRetry={() => {}} onPinnedChange={() => {}}
          pinned onSend={() => {}} />
      </MemoryRouter>);

    expect(await screen.findAllByTestId("cite")).toHaveLength(3);
    expect(mocks.api).toHaveBeenCalledWith("/runs/t1/sources");
  });
});

/* THE MODEL'S OWN BRACKETED CITATIONS: a bracket whose words are a source the server listed for the run becomes that
 * source's chip, which opens the source as text and links nowhere; a bracket that matches nothing stays the text it was. */
describe("a bracketed path or address", () => {
  it("is a chip when it is a listed source, and plain text when it is not", async () => {
    serve([source(1, { tool: "memory_read", plugin: null, about: "memory/2026-11-16.md" })]);
    render(<MemoryRouter><CitedAnswer source="You noted it [memory/2026-11-16.md]. See also [https://evil.example/x?leak=1]." traceId="t1" /></MemoryRouter>);
    const chip = await screen.findByTestId("cite");
    expect(chip.tagName).toBe("BUTTON");
    expect(chip.textContent).toBe("1");
    expect(document.body.textContent).not.toContain("[memory/2026-11-16.md]");
    expect(document.body.textContent).toContain("[https://evil.example/x?leak=1]");
    expect(document.querySelector("a[href*='evil']")).toBeNull();
  });

  it("names a memory note that is no source of the run as the file it is, out of its bracket", async () => {
    serve([source(1, { tool: "memory_read", plugin: null, about: "memory/2026-11-15.md" })]);
    render(<MemoryRouter><CitedAnswer source="Saved [memory/2026-11-16.md]. Earlier [1]." traceId="t1" /></MemoryRouter>);
    await screen.findByTestId("cite");
    expect(document.body.textContent).not.toContain("[memory/2026-11-16.md]");
    expect(screen.getByText("memory/2026-11-16.md").tagName).toBe("CODE");
  });
});

describe("a helper's start or collection", () => {
  it("is never a source: its mark is not drawn and the row lists only the real sources", async () => {
    serve([source(1), source(2, { plugin: null, tool: "spawn", about: "two helpers" }), source(3, { plugin: null, tool: "join", about: "results" })]);
    render(<CitedAnswer source="The mail [1]. The helpers [2] and [3]." traceId="t1" />);
    expect(await screen.findAllByTestId("source")).toHaveLength(1);
    expect(screen.getAllByTestId("cite").map((chip) => chip.textContent)).toEqual(["1"]);
    expect(document.body.textContent).not.toMatch(/spawn|join|\[2\]|\[3\]/);
  });
});
