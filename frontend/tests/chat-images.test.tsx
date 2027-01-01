/* Images in a message: a pasted or picked image is shown small in the box and goes with the words as a data URL; a model whose row says it
 * takes none is named before the send, and nothing is sent; a stored question draws its images from the chat's own image route. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), stream: vi.fn() }));

vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: mocks.api,
  stream: mocks.stream,
}));

import Chat from "../src/surfaces/chat/Chat";
import { TurnProvider } from "../src/kernel/lib/TurnStore";

class Watcher { observe() {} disconnect() {} unobserve() {} }

let takes = true;
let stored: unknown[] = [];
let chain: unknown = null;

beforeEach(() => {
  takes = true;
  stored = [];
  chain = null;
  vi.stubGlobal("ResizeObserver", Watcher);
  mocks.api.mockReset();
  mocks.stream.mockReset();
  mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
    if (path === "/models") {
      return Promise.resolve({ data: [
        { id: "openassist-auto", kind: "class", label: "Auto", provider: "the chat chain", tags: [] },
        { id: "custom/eyes", kind: "provider", provider: "custom", label: "eyes", tags: [], available: true, images: takes },
        { id: "custom/blind", kind: "provider", provider: "custom", label: "blind", tags: [], available: true, images: false },
      ] });
    }
    if (path === "/models/chain") {
      return Promise.resolve(chain ?? { chain: [{ model: "custom/eyes", available: true, answers_now: true, last_ok_ms: 1 }], asked_first: "custom/eyes" });
    }
    if (path.startsWith("/sessions/") && !init?.method) return Promise.resolve({ id: "s1", messages: stored, title: "x", tree: [], head_id: null, model: null });
    if (path.startsWith("/sessions?")) return Promise.resolve([]);
    if (path === "/approvals") return Promise.resolve([]);
    if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
    return Promise.resolve({});
  });
  mocks.stream.mockImplementation((_p: string, _b: unknown, onFrame: (n: string, p: unknown) => void) => {
    onFrame("accepted", { trace_id: "t1", message_id: 1 });
    onFrame("done", { status: "ok", output: "a cat", cost: 0 });
    return Promise.resolve();
  });
});

function open() {
  render(
    <TurnProvider>
      <MemoryRouter initialEntries={["/chat/s1"]}>
        <Routes><Route path="/chat/*" element={<Chat />} /></Routes>
      </MemoryRouter>
    </TurnProvider>);
}

const png = () => new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])], "cat.png", { type: "image/png" });

async function pasteAndSend() {
  const box = await screen.findByRole("textbox", { name: "message" });
  await waitFor(() => expect(mocks.api.mock.calls.some(([path]) => path === "/models")).toBe(true));
  fireEvent.paste(box, { clipboardData: { files: [png()] } });
  await screen.findByRole("img", { name: "image 1" });
  fireEvent.change(box, { target: { value: "what is this?" } });
  fireEvent.click(screen.getByRole("button", { name: "send" }));
}

describe("images in the composer", () => {
  it("sends a pasted image with the words, as a data URL, and draws it on the question", async () => {
    mocks.stream.mockImplementation((_p: string, _b: unknown, onFrame: (n: string, p: unknown) => void) => {
      onFrame("accepted", { trace_id: "t1", message_id: 1 });
      return new Promise(() => {});                                   // still running: the question drawn is the live turn's
    });
    open();
    await pasteAndSend();
    await waitFor(() => expect(mocks.stream).toHaveBeenCalled());
    const body = mocks.stream.mock.calls[0]![1] as { content: string; images?: string[] };
    expect(body.content).toBe("what is this?");
    expect(body.images).toHaveLength(1);
    expect(body.images![0]).toMatch(/^data:image\/png;base64,/);
    expect((await screen.findByTestId("thumbs")).querySelector("img")?.getAttribute("src")).toBe(body.images![0]);
    expect(screen.queryByRole("button", { name: "remove image 1" })).toBeNull();
  });

  it("names a model that takes no images before the send, and sends nothing", async () => {
    takes = false;
    open();
    await pasteAndSend();
    expect((await screen.findByTestId("image-note")).textContent).toBe("eyes does not take images. Pick a model that does, or remove the image.");
    expect(mocks.stream).not.toHaveBeenCalled();
    expect((screen.getByRole("textbox", { name: "message" }) as HTMLTextAreaElement).value).toBe("what is this?");
  });

  it("under Auto names the member the server says a turn asks first, the one the door checks, even when every member is cooling", async () => {
    chain = { chain: [{ model: "custom/blind", available: false }, { model: "custom/eyes", available: false }], asked_first: "custom/blind" };
    open();
    await waitFor(() => expect(mocks.api.mock.calls.some(([path]) => path === "/models/chain")).toBe(true));
    await pasteAndSend();
    expect((await screen.findByTestId("image-note")).textContent).toBe("blind does not take images. Pick a model that does, or remove the image.");
    expect(mocks.stream).not.toHaveBeenCalled();
  });

  it("puts the words and the images back in the box when the door refuses the images, and says why", async () => {
    const { ApiError } = await import("../src/kernel/lib/api");
    const why = "eyes does not take images, so nothing was sent. Pick a model that does, or send the message without the image.";
    mocks.stream.mockImplementation(() => Promise.reject(new ApiError(422, why)));
    open();
    await pasteAndSend();
    await waitFor(() => expect(mocks.stream).toHaveBeenCalled());
    expect((await screen.findByTestId("image-note")).textContent).toBe(why);
    expect((screen.getByRole("textbox", { name: "message" }) as HTMLTextAreaElement).value).toBe("what is this?");
    expect(screen.getByRole("button", { name: "remove image 1" })).toBeTruthy();
    expect(screen.getAllByText(why)).toHaveLength(1);                  // the note only: no failed turn is drawn for a message nothing kept
  });

  it("refuses a file that is not an image of an allowed type, in words", async () => {
    open();
    const box = await screen.findByRole("textbox", { name: "message" });
    fireEvent.change(screen.getByTestId("attach-input"), { target: { files: [new File(["<svg/>"], "x.svg", { type: "image/svg+xml" })] } });
    expect((await screen.findByTestId("image-note")).textContent).toBe("x.svg is not a PNG, JPEG, GIF or WebP image.");
    expect(box).toBeTruthy();
  });

  it("refuses an image whose base64 would pass the provider's 5 MB, before reading it", async () => {
    open();
    await screen.findByRole("textbox", { name: "message" });
    const big = new File([new Uint8Array(4 * 1024 * 1024)], "big.png", { type: "image/png" });
    fireEvent.change(screen.getByTestId("attach-input"), { target: { files: [big] } });
    expect((await screen.findByTestId("image-note")).textContent)
      .toBe("big.png is over 3.75 MB, the most an image can be (5 MB once encoded for the model).");
    expect(screen.queryByTestId("thumbs")).toBeNull();
  });

  describe("focus and an edit of a question", () => {
    const PENCIL = { name: "change this question and try again" };
    const box = () => screen.getByRole<HTMLTextAreaElement>("textbox", { name: "your question, as you want to ask it" });
    const start = async () => { fireEvent.click(await screen.findByRole("button", PENCIL)); return box(); };
    beforeEach(() => {
      stored = [{ id: 1, seq: 0, role: "user", content: "what is this?" }, { id: 2, seq: 1, role: "assistant", content: "a cat", status: "ok", trace_id: "t0" }];
      open();
    });

    it("opens with the caret at the end of the question", async () => {
      const at = await start();
      expect(document.activeElement).toBe(at);
      expect(at.selectionStart).toBe("what is this?".length);
    });

    it("gives focus back to the pencil when it is cancelled, by Escape or by its button", async () => {
      fireEvent.keyDown(await start(), { key: "Escape" });
      expect(document.activeElement).toBe(screen.getByRole("button", PENCIL));
      await start();
      fireEvent.click(screen.getByRole("button", { name: "keep what I asked" }));
      expect(document.activeElement).toBe(screen.getByRole("button", PENCIL));
    });

    it("moves focus to the message box when it is sent, where the next thing is typed", async () => {
      const at = await start();
      fireEvent.change(at, { target: { value: "what kind?" } });
      fireEvent.keyDown(at, { key: "Enter" });
      await waitFor(() => expect(mocks.stream).toHaveBeenCalled());
      expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "message" }));
    });
  });

  describe("an edit of a question with an image", () => {
    const withImage = () => {
      stored = [{ id: 1, seq: 0, role: "user", content: "what is this?", images: [{ id: 7, media_type: "image/png" }] },
                { id: 2, seq: 1, role: "assistant", content: "a cat", status: "ok", trace_id: "t0" }];
    };
    const editIt = async () => {
      open();
      await screen.findByRole("img", { name: "image 1" });
      await waitFor(() => expect(mocks.api.mock.calls.some(([path]) => path === "/models")).toBe(true));
      fireEvent.click(await screen.findByRole("button", { name: "change this question and try again" }));
      fireEvent.change(await screen.findByRole("textbox", { name: "your question, as you want to ask it" }), { target: { value: "what kind?" } });
    };

    it("shows the image with a remove button, and keeps it by its id", async () => {
      withImage();
      await editIt();
      expect(screen.getByRole("button", { name: "remove image 1" })).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "ask this instead" }));
      await waitFor(() => expect(mocks.stream).toHaveBeenCalled());
      expect(mocks.stream.mock.calls[0]![1]).toMatchObject({ content: "what kind?", replaces: 1, images: [7] });
    });

    it("sends an empty list when the image was removed, which drops it", async () => {
      withImage();
      await editIt();
      fireEvent.click(screen.getByRole("button", { name: "remove image 1" }));
      fireEvent.click(screen.getByRole("button", { name: "ask this instead" }));
      await waitFor(() => expect(mocks.stream).toHaveBeenCalled());
      expect(mocks.stream.mock.calls[0]![1]).toMatchObject({ content: "what kind?", replaces: 1, images: [] });
    });

    it("warns before an edit that keeps an image goes to a model that takes none, and sends nothing until it is removed", async () => {
      takes = false;
      withImage();
      await editIt();
      expect((await screen.findByTestId("edit-image-note")).textContent).toBe("eyes does not take images. Pick a model that does, or remove the image.");
      fireEvent.click(screen.getByRole("button", { name: "ask this instead" }));
      expect(mocks.stream).not.toHaveBeenCalled();
      fireEvent.click(screen.getByRole("button", { name: "remove image 1" }));
      fireEvent.click(screen.getByRole("button", { name: "ask this instead" }));
      await waitFor(() => expect(mocks.stream).toHaveBeenCalled());
      expect(mocks.stream.mock.calls[0]![1]).toMatchObject({ replaces: 1, images: [] });
    });
  });

  it("draws a stored question's images from the chat's own image route", async () => {
    stored = [{ id: 1, seq: 0, role: "user", content: "what is this?", images: [{ id: 7, media_type: "image/png" }] },
              { id: 2, seq: 1, role: "assistant", content: "a cat", status: "ok", trace_id: "t0" }];
    open();
    const img = (await screen.findByRole("img", { name: "image 1" })) as HTMLImageElement;
    expect(img.getAttribute("src")).toBe("/api/v1/sessions/s1/images/7");
  });
});
