/* The model pick is a pill that names the model and opens the model menu (`kernel/ui/ModelMenu`): Auto at the top with its reason, then Local, Free cloud and Your endpoints, each model with a
 * hint of where it runs and a check on the current one, and "Manage models…" last. Nothing else is offered: a catalog name no endpoint answers was how every turn got refused. The
 * pick lives in the composer's box. */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi, afterEach } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { ModelPick, type Listed } from "../src/surfaces/chat/ModelPick";
import { type ChainHealth, Composer } from "../src/surfaces/chat/Composer";
import { TurnProvider } from "../src/kernel/lib/TurnStore";

const CHAIN: ChainHealth = {
  answers_now: "custom/gemini-3.6-flash",
  chain: [
    { model: "custom/gemini-3.6-pro", available: false, answers_now: false,
      reason: "rate-limited", unavailable_until_ms: new Date(2026, 8, 24, 14, 30).getTime() },
    { model: "custom/gemini-3.6-flash", available: true, answers_now: true, last_ok_ms: 1_760_000_000_000 },
  ],
};

/* The rows are `GET /models`' own: Auto arrives with `provider: "the chat chain"` and `kind: "class"`
   because the server gives every row that is not a provider's a provider word, so a picker that
   groups by `provider` alone draws a second Auto. */
const LISTED: Listed[] = [
  { id: "openassist-auto", provider: "the chat chain", label: "Auto", tags: [], kind: "class" },
  { id: "custom/gemini-3.6-pro", provider: "custom", label: "gemini-3.6-pro", tags: [], available: true, kind: "provider" },
  { id: "custom/gemini-3.6-flash", provider: "custom", label: "gemini-3.6-flash", tags: [], available: true, kind: "provider" },
  { id: "custom/gemini-3-flash-preview", provider: "custom", label: "gemini-3-flash-preview", tags: [], available: true, kind: "provider" },
  { id: "ollama-local/qwen3.8", provider: "ollama-local", label: "qwen3.8", tags: ["local"], available: true, kind: "provider" },
];

function draw(model = "openassist-auto", onModel: (id: string) => void = () => {},
              extra: Partial<React.ComponentProps<typeof ModelPick>> = {}) {
  const view = render(
    <MemoryRouter>
      <TurnProvider>
        <ModelPick model={model} onModel={onModel} chain={CHAIN} models={LISTED} {...extra} />
      </TurnProvider>
    </MemoryRouter>);
  const pill = screen.getByRole("combobox", { name: "model" });
  return { view, pill };
}

/** The pill opened: the menu's rows, in order, as the owner would tap them. */
async function opened(pill: HTMLElement) {
  fireEvent.click(pill);
  const menu = within(await screen.findByRole("dialog", { name: "Choose a model" }));
  const options = menu.getAllByRole("option").map((o) => ({ el: o as HTMLButtonElement, name: o.getAttribute("aria-label") ?? "", text: o.textContent || "", off: (o as HTMLButtonElement).disabled }));
  return { menu, options };
}

describe("the model pick", () => {
  it("names the model in the pill, short, with the whole name on hover", () => {
    const { pill, view } = draw();
    expect(pill.textContent).toBe("Auto · gemini-3.6-flash");
    expect(pill.getAttribute("title")).toContain("custom/gemini-3.6-flash");
    view.unmount();
    expect(draw("ollama-local/qwen3.8").pill.textContent).toBe("qwen3.8");
  });

  it("says plain Auto while the member that would be asked first has never answered, and in the menu's reason too", async () => {
    const unheard: ChainHealth = { answers_now: "custom/gemini-3.6-flash", chain: [
      { model: "custom/gemini-3.6-flash", available: true, answers_now: true, last_ok_ms: null }] };
    const { pill } = draw("openassist-auto", () => {}, { chain: unheard });
    expect(pill.textContent).toBe("Auto");
    expect(pill.getAttribute("title")).not.toContain("gemini");
    const { options } = await opened(pill);
    expect(options[0]?.text).not.toContain("Answering now");
    expect(options[0]?.text, "a chain that has a member to ask is not 'none answers'").not.toContain("None answers");
  });

  it("offers Auto with its reason, then every listed model with the local ones first, and nothing the catalog merely names", async () => {
    const { pill } = draw();
    const { options } = await opened(pill);
    expect(options.map((o) => o.name)).toEqual(["Auto", "ollama-local/qwen3.8", "custom/gemini-3.6-pro", "custom/gemini-3.6-flash", "custom/gemini-3-flash-preview"]);
    expect(options[0]?.text).toContain("recommended");
    expect(options[0]?.text).toContain("Your main model, then your fallbacks in order; the first that answers takes the message. Answering now: gemini-3.6-flash.");
  });

  it("draws Auto once, as the menu's own first row, however the server words its row", async () => {
    const { pill } = draw();
    const { options, menu } = await opened(pill);
    expect(options.filter((o) => o.text.startsWith("Auto"))).toHaveLength(1);
    expect(menu.queryByRole("heading", { name: /the chat chain/ })).toBeNull();
  });

  it("names a model in full to a screen reader, and groups them Local and Your endpoints, each row saying where it runs", async () => {
    const { pill } = draw();
    const { options, menu } = await opened(pill);
    expect(options.slice(1).map((o) => o.name).sort()).toEqual(LISTED.filter((row) => row.kind === "provider").map((row) => row.id).sort());
    expect(menu.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual(["Local", "Your endpoints"]);
    expect(options.find((o) => o.name === "ollama-local/qwen3.8")?.text).toBe("qwen3.8private, stays on your network");
    expect(options.find((o) => o.name === "custom/gemini-3-flash-preview")?.text).toBe("gemini-3-flash-previewcloud · sent to custom");
  });

  it("puts a free pool under Free cloud, between the local models and the owner's own endpoints", async () => {
    const free: Listed = { id: "freellmapi/gemini-flash", provider: "freellmapi", label: "gemini-flash", tags: [], available: true, kind: "provider" };
    const { pill } = draw("openassist-auto", () => {}, { models: [...LISTED, free] });
    const { menu } = await opened(pill);
    expect(menu.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual(["Local", "Free cloud", "Your endpoints"]);
  });

  it("shows a cooling chain member's reason and when it is back, and does not offer it", async () => {
    const { pill } = draw();
    const cooling = (await opened(pill)).options.find((o) => o.name === "custom/gemini-3.6-pro");
    expect(cooling?.text).toContain("rate-limited until");
    expect(cooling?.off).toBe(true);
  });

  it("puts a check on the current model, and on Auto when Auto is the pick", async () => {
    const { options } = await opened(draw("ollama-local/qwen3.8").pill);
    expect(options.filter((o) => o.el.getAttribute("aria-selected") === "true").map((o) => o.name)).toEqual(["ollama-local/qwen3.8"]);
  });

  it("hands the owner's pick up, Auto included, and closes the menu", async () => {
    const picked = vi.fn();
    const { pill } = draw("custom/gemini-3.6-flash", picked);
    fireEvent.click((await opened(pill)).options.find((o) => o.name === "ollama-local/qwen3.8")!.el);
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click((await opened(pill)).options.find((o) => o.text.startsWith("Auto"))!.el);
    expect(picked.mock.calls.map(([id]) => id)).toEqual(["ollama-local/qwen3.8", "openassist-auto"]);
  });

  it("closes on Escape and on a click elsewhere, and leaves the pick alone", async () => {
    const picked = vi.fn();
    const { pill } = draw("custom/gemini-3.6-flash", picked);
    await opened(pill);
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    await opened(pill);
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(picked).not.toHaveBeenCalled();
  });

  it("searches the models instead of listing hundreds: a group shows its first few and says how many more a search narrows to", async () => {
    const many: Listed[] = [...LISTED.slice(0, 1), ...Array.from({ length: 30 }, (_, i) => (
      { id: `ollama-local/model-${i}`, provider: "ollama-local", label: `model-${i}`, tags: ["local"], available: true, kind: "provider" }))];
    const { pill } = draw("openassist-auto", () => {}, { models: many });
    const { menu, options } = await opened(pill);
    expect(options).toHaveLength(1 + 6);
    expect(menu.getByText("24 more: type to search them.")).toBeTruthy();
    fireEvent.change(menu.getByRole("searchbox", { name: "Search models" }), { target: { value: "model-2" } });
    expect(menu.getAllByRole("option").map((o) => o.getAttribute("aria-label"))).toEqual(
      ["ollama-local/model-2", ...Array.from({ length: 10 }, (_, i) => `ollama-local/model-2${i}`)]);
    fireEvent.change(menu.getByRole("searchbox", { name: "Search models" }), { target: { value: "no such model" } });
    expect(menu.getByText("No model matches that.")).toBeTruthy();
  });

  it("ends in Manage models…, the ONE way to the Models page: the pill has no 'add a provider' line beside it", async () => {
    const { pill } = draw();
    expect(screen.queryByRole("link", { name: /Models/ })).toBeNull();
    const { menu } = await opened(pill);
    const link = menu.getByRole("link", { name: "Manage models…" });
    expect(link.getAttribute("href")).toBe("/models");
    fireEvent.click(link);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("says a failed read of the models, with Retry", () => {
    const retry = vi.fn();
    draw("openassist-auto", () => {}, { models: null, modelsError: "the console is down", onRetry: retry, compact: true });
    expect(screen.getByRole("alert").textContent).toContain("Could not read the models: the console is down");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(retry).toHaveBeenCalled();
  });

  it("says nothing about nobody answering until the chain has been read, so the box does not jump as the page loads", () => {
    for (const models of [null, LISTED]) {
      const { pill, view } = draw("openassist-auto", () => {}, { chain: null, models, compact: true });
      expect(pill.textContent).toBe("Auto");
      view.unmount();
    }
  });

  it("says nobody answers when the chain could not be read, and the menu is still the way to fix it", async () => {
    const { pill } = draw("openassist-auto", () => {}, { chain: null, chainError: "the console is down", compact: true });
    expect(pill.textContent).toBe("Auto · nobody answers now");
    expect((await opened(pill)).menu.getByRole("link", { name: "Manage models…" }).getAttribute("href")).toBe("/models");
  });

  it("never reads Auto of the model beside the Auto mode: the mode's own word is Auto, so the pill names the model or says Your models", () => {
    const unheard: ChainHealth = { answers_now: "custom/gemini-3.6-flash", chain: [
      { model: "custom/gemini-3.6-flash", available: true, answers_now: true, last_ok_ms: null }] };
    const failed: ChainHealth = { answers_now: null, chain: [
      { model: "custom/gemini-3.6-flash", available: true, answers_now: false, last_failed: true }] };
    const says = (extra: Partial<React.ComponentProps<typeof ModelPick>>) => {
      const { pill, view } = draw("openassist-auto", () => {}, { autoMode: true, ...extra });
      const text = pill.textContent;
      view.unmount();
      return text;
    };
    expect(says({})).toBe("gemini-3.6-flash");
    expect(says({ chain: unheard })).toBe("Your models");
    expect(says({ chain: null, chainError: "the console is down" })).toBe("Your models · nobody answers now");
    expect(says({ chain: failed })).toBe("Your models · last try failed");
    for (const chain of [CHAIN, unheard, failed, null]) expect(says({ chain })).not.toMatch(/\bAuto\b/);
    // Another mode leaves the pill as it was, and a model the owner chose is named whatever the mode.
    expect(draw("openassist-auto", () => {}, { autoMode: false }).pill.textContent).toBe("Auto · gemini-3.6-flash");
  });

  it("keeps a stale pick visible and checked, never silently Auto, and says it is not listed", async () => {
    const { pill } = draw("custom/deepseek-v3-0324");
    expect(pill.textContent).toBe("deepseek-v3-0324");
    const { options } = await opened(pill);
    const stale = options.find((o) => o.text.includes("not listed"));
    expect(stale?.off).toBe(true);
    expect(stale?.el.getAttribute("aria-selected")).toBe("true");
    expect(options).toHaveLength(6);
  });
});

describe("float band", () => {
  describe("the pill and jump to latest over the thread", () => {
    const box = (pinned: boolean) => render(
      <TurnProvider><MemoryRouter>
        <Composer draft="" onDraft={() => {}} onSend={() => {}} onStop={() => {}} busy={false} pinned={pinned} onJumpToLatest={() => {}} runState="done" />
      </MemoryRouter></TurnProvider>);

    it("stand on a band of the page's colour while the reader is away from the bottom", () => {
      box(false);
      const float = screen.getByTestId("composer-float");
      expect(float.getAttribute("data-band")).toBe("true");
      expect(float.className).toContain("var(--bg)");
      expect(screen.getByTestId("run-state")).toBeTruthy();
    });

    it("draw no band at the bottom, where neither is drawn", () => {
      box(true);
      const float = screen.getByTestId("composer-float");
      expect(float.getAttribute("data-band")).toBeNull();
      expect(float.className).not.toContain("var(--bg)");
    });
  });
});

describe("phone run", () => {
  const draw = (busy: boolean, onMode: (mode: string) => void = () => {}) => render(
    <TurnProvider>
      <MemoryRouter>
        <Composer draft="" onDraft={() => {}} onSend={() => {}} onStop={() => {}} onMode={onMode} busy={busy} pinned onJumpToLatest={() => {}} mode="accept_edits"
          pick={<button type="button" aria-label="model">Auto</button>} />
      </MemoryRouter>
    </TurnProvider>);

  afterEach(() => { vi.unstubAllGlobals(); });

  describe("the composer on a phone", () => {
    it("gives the mode's place to Stop while a run goes, never draws the foot's line, and keeps Stop, the model and the box", () => {
      draw(true);
      expect(screen.getByTestId("mode-bar").className).toContain("max-nav:hidden");
      expect(screen.getByTestId("composer-foot").className).toContain("max-nav:hidden");
      expect(screen.getByRole("button", { name: "stop this run" })).toBeTruthy();
      expect(screen.getByRole("button", { name: "model" })).toBeTruthy();
      expect(screen.getByRole("textbox", { name: "message" })).toBeTruthy();
    });

    it("draws the mode when nothing is running, and the foot's line only at a desk", () => {
      draw(false);
      expect(screen.getByTestId("mode-bar").className).not.toContain("max-nav:hidden");
      expect(screen.getByTestId("composer-foot").className).toContain("max-nav:hidden");
    });

    it("names the mode on one button in the row with the model and Send, and offers the four, each with what it asks for, in a sheet", async () => {
      vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("47.5rem"), media: query, addEventListener() {}, removeEventListener() {} }));
      const onMode = vi.fn();
      draw(false, onMode);
      expect(screen.queryByRole("group", { name: "Mode" }), "not the four segments").toBeNull();
      const row = screen.getByTestId("ask-row");
      const mode = within(row).getByRole("button", { name: "Mode: Accept edits" });
      expect(within(row).getByRole("button", { name: "model" })).toBeTruthy();
      expect(within(row).getByRole("button", { name: "send" })).toBeTruthy();
      fireEvent.click(mode);
      const sheet = await screen.findByRole("dialog", { name: "Mode" });
      expect(within(sheet).getByRole("button", { name: /^Accept edits/, pressed: true })).toBeTruthy();
      fireEvent.click(within(sheet).getByRole("button", { name: /^Plan/ }));
      expect(onMode).toHaveBeenCalledWith("plan");
    });
  });
});

/* AT 390 PX THE MODEL PICK AND SEND NEVER OVERLAP. jsdom lays nothing out, so the classes that keep them apart are read (the real widths are walked at 390 in a browser): the
   mode, the pill and Send are one row that does not wrap; Send and the mode hold their size, and the pill is the one that gives way, by cutting its name short. */
describe("the model pick and Send at phone width", () => {
  const classes = (el: Element) => (el.getAttribute("class") ?? "").split(/\s+/);

  function draw(over: Partial<React.ComponentProps<typeof Composer>> = {}) {
    render(
      <TurnProvider><MemoryRouter>
        <Composer draft="" onDraft={() => {}} onSend={() => {}} onStop={() => {}} onMode={() => {}} busy={false} pinned onJumpToLatest={() => {}} mode="accept_edits"
          pick={<ModelPick model="custom/gemini-3.6-pro-a-long-name" onModel={() => {}} chain={CHAIN} models={LISTED} />} {...over} />
      </MemoryRouter></TurnProvider>);
    return screen.getByTestId("ask-row");
  }

  it("keeps the mode, the pill and Send in one row that never wraps, so the pill cannot drop under Send", () => {
    const row = draw();
    expect(classes(row)).toEqual(expect.arrayContaining(["flex", "basis-full", "min-w-0", "items-center"]));
    expect(classes(row)).not.toContain("flex-wrap");
    expect(classes(row.firstElementChild!), "the mode keeps its size").toContain("shrink-0");
  });

  it("lets the pill give way, cut short at 9rem with an ellipsis, while Send stays a 44px circle that does not shrink", () => {
    const row = draw();
    const pill = within(row).getByRole("combobox", { name: "model" });
    expect(classes(pill)).toEqual(expect.arrayContaining(["min-w-0", "max-nav:max-w-[9rem]"]));
    expect(pill.querySelector(".truncate"), "the name is the part that is cut").toBeTruthy();
    const send = within(row).getByRole("button", { name: "send" });
    expect(classes(send)).toEqual(expect.arrayContaining(["shrink-0", "max-nav:size-11"]));
    expect(classes(send.parentElement!), "the controls shrink around Send, never over it").toEqual(expect.arrayContaining(["min-w-0", "items-center"]));
  });
});

describe("scope act", () => {
  function drawAct() {
    render(
      <TurnProvider>
        <Composer draft="" onDraft={() => {}} onSend={() => {}} onStop={() => {}}
          busy={false} pinned={true} onJumpToLatest={() => {}} mode="manual" />
      </TurnProvider>);
  }

  describe("composer scope line per mode", () => {
    it("names what Manual actually asks for, not a blanket line", () => {
      drawAct();
      expect(screen.queryByText("Tools require approval")).toBeNull();
      expect(screen.getByText("Asks before every edit and command; read-only commands run. Asks before anything leaves.")).toBeTruthy();
    });

    it("says what Accept edits lets run and what still asks", () => {
      render(
        <TurnProvider>
          <Composer draft="" onDraft={() => {}} onSend={() => {}} onStop={() => {}}
            busy={false} pinned={true} onJumpToLatest={() => {}} mode="accept_edits" />
        </TurnProvider>);
      expect(screen.getByText("Edits and builds in its sandbox run without asking. Asks before deletes, downloaded scripts and anything that leaves.")).toBeTruthy();
    });
  });

  describe("composer foot and mode control", () => {
    it("says only what the mode asks for and the one key, as the prototype's foot does", () => {
      drawAct();
      expect(document.querySelector("kbd")!.parentElement!.textContent).toBe("⏎ send");
      expect(screen.queryByText(/new line/)).toBeNull();
    });

    it("draws the mode control under the text only when it can change the mode", () => {
      const { rerender } = render(
        <TurnProvider>
          <Composer draft="" onDraft={() => {}} onSend={() => {}} onStop={() => {}}
            busy={false} pinned={true} onJumpToLatest={() => {}} mode="plan" onMode={() => {}} />
        </TurnProvider>);
      expect(screen.getByRole("group", { name: "Mode" })).toBeTruthy();
      rerender(
        <TurnProvider>
          <Composer draft="" onDraft={() => {}} onSend={() => {}} onStop={() => {}}
            busy={false} pinned={true} onJumpToLatest={() => {}} mode="plan" />
        </TurnProvider>);
      expect(screen.queryByRole("group", { name: "Mode" })).toBeNull();
    });
  });

  describe("the model pick follows the phone", () => {
    afterEach(() => vi.unstubAllGlobals());
    const pick = <select aria-label="model"><option>Auto</option></select>;
    const draw = () => render(
      <TurnProvider>
        <Composer draft="" onDraft={() => {}} onSend={() => {}} onStop={() => {}}
          busy={false} pinned={true} onJumpToLatest={() => {}} mode="accept_edits" onMode={() => {}} pick={pick} />
      </TurnProvider>);

    it("sits in the box beside Send on a desktop", () => {
      draw();
      const box = screen.getByRole("textbox", { name: "message" }).parentElement!;
      expect(within(box).getByRole("combobox", { name: "model" })).toBeTruthy();
      expect(within(box).getByRole("group", { name: "Mode" })).toBeTruthy();
    });

    it("draws the model pick on a phone too, in the box beside the mode and Send, and no Attach (it is not built): the owner picks the model, on any screen", () => {
      vi.stubGlobal("matchMedia", (query: string) => ({
        matches: true, media: query, addEventListener: () => {}, removeEventListener: () => {} }));
      draw();
      const box = screen.getByRole("textbox", { name: "message" }).parentElement!;
      expect(within(box).getByRole("combobox", { name: "model" }), "the pick is in the box on a phone").toBeTruthy();
      expect(within(box).getByRole("button", { name: "Mode: Accept edits" }), "a phone's mode is one button that names it").toBeTruthy();
      expect(within(box).queryByRole("button", { name: /Attach/ })).toBeNull();
      expect(within(box).getByRole("button", { name: "send" })).toBeTruthy();
    });
  });

  describe("composer when a card waits", () => {
    const draw = (cardWaits?: boolean) => render(
      <TurnProvider>
        <Composer draft="" onDraft={() => {}} onSend={() => {}} onStop={() => {}} busy={false} pinned={true} onJumpToLatest={() => {}} mode="accept_edits" cardWaits={cardWaits} />
      </TurnProvider>);

    it("says before it happens that a message closes the card", () => {
      draw(true);
      expect(screen.getByTestId("card-waits").textContent).toBe("A card is waiting for you. Sending a message closes it, and what it held will not run.");
    });

    it("says nothing when no card waits", () => {
      draw(false);
      expect(screen.queryByTestId("card-waits")).toBeNull();
    });
  });
});

describe("touch", () => {
  function draw(busy: boolean) {
    render(
      <TurnProvider>
        <Composer draft="" onDraft={() => {}} onSend={() => {}} onStop={() => {}}
          busy={busy} pinned={true} onJumpToLatest={() => {}} mode="plan"
          pick={<select aria-label="model"><option>Auto</option></select>} />
      </TurnProvider>);
  }

  describe("composer touch targets", () => {
    it("Send is a round 36px control that reaches 44px on a phone", () => {
      draw(false);
      const send = screen.getByRole("button", { name: "send" });
      for (const cls of ["rounded-full", "size-9", "max-nav:size-11"]) expect(send.className).toContain(cls);
    });

    it("Stop is a neutral line button while a turn runs (never the --stop hue), and Send is gone", () => {
      draw(true);
      const stop = screen.getByRole("button", { name: "stop this run" });
      expect(stop.textContent).toBe("Stop");
      expect(stop.className).toContain("border-line-hi");
      expect(stop.className).not.toContain("bg-stop");
      expect(stop.className).toContain("max-nav:h-11");
      expect(screen.queryByRole("button", { name: "send" })).toBeNull();
    });

    it("holds the model pill in the box, before the round control", () => {
      draw(false);
      const pick = screen.getByRole("combobox", { name: "model" });
      const send = screen.getByRole("button", { name: "send" });
      expect(pick.parentElement).toBe(send.parentElement);
      expect(pick.compareDocumentPosition(send) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });

    it("names what the mode asks for under the box", () => {
      draw(false);
      expect(screen.getByText("Proposes a plan card first. Nothing runs until you accept.")).toBeTruthy();
    });
  });

  describe("composer busy-keyboard gesture", () => {
    function drawBusy(onStop: () => void, onSend: () => void) {
      render(
        <TurnProvider>
          <Composer draft="typed while busy" onDraft={() => {}} onSend={onSend}
            onStop={onStop} busy={true} pinned={true} onJumpToLatest={() => {}} />
        </TurnProvider>);
    }

    it("⌘/Ctrl+Enter while busy stops the run and sends nothing", () => {
      let stopped = 0, sent = 0;
      drawBusy(() => { stopped++; }, () => { sent++; });
      fireEvent.keyDown(screen.getByLabelText("message"), { key: "Enter", metaKey: true });
      expect(stopped).toBe(1);
      expect(sent).toBe(0);
    });

    it("plain Enter while busy still sends (the stop branch must not swallow it)", () => {
      let stopped = 0, sent = 0;
      drawBusy(() => { stopped++; }, () => { sent++; });
      fireEvent.keyDown(screen.getByLabelText("message"), { key: "Enter" });
      expect(stopped).toBe(0);
      expect(sent).toBe(1);
    });
  });

  describe("the Attach control is not drawn", () => {
    it("is not in the box: attachments are not built, and a control that only says so is a LATER surface", () => {
      draw(false);
      expect(screen.queryByRole("button", { name: /Attach/ })).toBeNull();
      expect(screen.getByRole("combobox", { name: "model" })).toBeTruthy();
    });
  });
});

describe("the pill on a phone (m5)", () => {
  afterEach(() => vi.unstubAllGlobals());
  it("names the model in one short word, Auto's answering one included, and keeps the whole name in its title", () => {
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("47.5rem"), media: query, addEventListener() {}, removeEventListener() {} }));
    const { pill, view } = draw();
    expect(pill.textContent).toBe("gemini-3.6-flash");
    expect(pill.getAttribute("title")).toContain("custom/gemini-3.6-flash");
    view.unmount();
    expect(draw("ollama-local/qwen2.5:7b-instruct").pill.textContent).toBe("qwen2.5");
  });
});
