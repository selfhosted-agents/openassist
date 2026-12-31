/* The late path: the first-run grace has ended (the owner took longer than 30 minutes, or ran the steps again), so saving the tested
 * chat model answers `presence_required`. The steps are drawn bare, outside the shell, so the shell's password sheet is mounted there too
 * (`kernel/shell/App.tsx`): it asks with the server's words, the same save goes again with the password, and the steps end on a chat that can
 * answer. Driven through the REAL `api.ts`; only `fetch` is faked. */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PresenceAsk } from "../src/kernel/shell/PresenceAsk";
import { PRESENCE_FIELD } from "../src/kernel/lib/presence";
import Welcome from "../src/surfaces/welcome/Welcome";

const typed = ["owner", "typed", "this"].join("-");
const lever = (key: string, value: unknown) => ({ key, label: key, help: "", kind: "enum", unit: "", choices: [], minimum: null, maximum: null, value, source: "default" });

function door() {
  let chain: string[] = [];
  const saves: Record<string, unknown>[] = [];
  const fetched = vi.fn((url: string, init?: RequestInit) => {
    const path = new URL(url, "http://door").pathname.replace("/api/v1", "");
    const json = (body: unknown, code = 200) =>
      Promise.resolve(new Response(JSON.stringify(body), { status: code, headers: { "content-type": "application/json" } }));
    if (path === "/settings" && init?.method === "PUT") {
      const body = JSON.parse(String(init.body)) as Record<string, unknown> & { values: Record<string, unknown> };
      saves.push(body);
      if ("models.chain" in body.values && !body[PRESENCE_FIELD]) return json({ error: "presence_required", detail: "Use qwen3.8 on Ollama as your chat model" }, 403);
      if (body.values["models.chain"]) chain = body.values["models.chain"] as string[];
      return json({ saved: body.values, settings: [] });
    }
    if (path === "/settings") return json({ settings: [{ ...lever("models.chain", chain), kind: "list" }, lever("setup.state", "new"), lever("setup.preset", "")] });
    if (path === "/providers") return json({ providers: [{ slug: "ollama-local", name: "Ollama", group: "local", on_machine: true, needs_key: false, state: "ready" }] });
    if (path === "/providers/ollama-local/models") return json({ models: [{ id: "qwen3.8" }] });
    if (path === "/providers/ollama-local/test") return json({ ok: true, model: "qwen3.8", said: "hello" });
    if (path === "/spaces/presets") return json([]);
    if (path === "/plugins/checked") return json([]);
    if (path === "/account") return json({ username: "robin" });
    return json({});
  });
  return { fetched, saves };
}

const Where = () => <output data-testid="where">{useLocation().pathname}</output>;

afterEach(() => { vi.unstubAllGlobals(); });

describe("the first-run steps after their grace has ended", () => {
  it("ask for the password in the steps' own view, save the tested model with it, and end on a chat that can answer", async () => {
    const { fetched, saves } = door();
    vi.stubGlobal("fetch", fetched);
    render(
      <MemoryRouter initialEntries={["/welcome?step=3"]}>
        <Routes><Route path="/welcome" element={<><Welcome /><PresenceAsk /></>} /><Route path="*" element={<Where />} /></Routes>
      </MemoryRouter>);
    fireEvent.click(await screen.findByRole("radio", { name: /Ollama/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Send a test message" }));
    expect((await screen.findByTestId("presence-action")).textContent).toBe("Use qwen3.8 on Ollama as your chat model");
    const sheet = within(screen.getByRole("dialog"));
    fireEvent.change(sheet.getByLabelText("Password"), { target: { value: typed } });
    fireEvent.click(sheet.getByRole("button", { name: "Continue" }));
    expect((await screen.findByTestId("test-reply")).textContent).toContain("qwen3.8 answered");
    expect(saves.at(-1)).toEqual({ values: { "models.chain": ["ollama-local/qwen3.8"] }, [PRESENCE_FIELD]: typed });
    fireEvent.click(await screen.findByRole("button", { name: "Continue" }));
    fireEvent.click(await screen.findByRole("button", { name: /^Continue/ }));
    expect(await screen.findByRole("heading", { name: /^Ready, robin\./ })).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Your first question"), { target: { value: "Hello there" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/chat"));
  });
});
