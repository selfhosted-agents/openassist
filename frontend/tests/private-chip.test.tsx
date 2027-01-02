/* The chip by the composer that says why a chat is private: the sentinel's codes for what it read since Start clean (`GET /sessions/{id}/private`) in plain words, the reason in its
 * tooltip, and Start clean one tap away. Nothing is drawn for a chat that read nothing private, or when the sentinel could not be asked. The codes are `contracts/private-sources.vectors.json`,
 * which the sentinel's own test (`gateway/internal/policy/taint_session_test.go`) holds the other side of. */
import { readFileSync } from "node:fs";

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), approvals: { revision: "" } }));
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<Record<string, unknown>>()), api: mocks.api }));
/* Start clean from the thread menu or another tab moves the approvals revision, not the runs one. */
vi.mock("../src/kernel/lib/stream", async (real) => {
  const actual = await real<Record<string, unknown> & { useRevision: (kind: string) => string }>();
  return { ...actual, useRevision: (kind: string) => (kind === "approvals" ? mocks.approvals.revision : actual.useRevision(kind)) };
});

import { PrivateChip } from "../src/surfaces/chat/PrivateChip";

let reads: unknown[];
beforeEach(() => {
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
    if (path === "/sessions/s1/private") {
      const next = reads.length > 1 ? reads.shift() : reads[0];
      return next instanceof Error ? Promise.reject(next) : Promise.resolve({ private: next });
    }
    if (path === "/sessions/s1/start-clean" && init?.method === "POST") return Promise.resolve({ clean: true });
    return Promise.reject(new Error(`unexpected ${path}`));
  });
});

describe("the private chip", () => {
  it("says what changed for the owner (m19), with what it read and why in its tooltip", async () => {
    reads = [["notes", "connector:github"]];
    render(<PrivateChip session="s1" />);
    const chip = await screen.findByTestId("private-chip");
    expect(chip.textContent).toContain("Private · writes and sends ask first in this chat");
    expect(chip.getAttribute("title")).toContain("your notes or mail; the github connector");
    expect(chip.getAttribute("title")).toContain("Start clean");
    expect(chip.getAttribute("title"), "a cloud reader on the chat's own provider may read pages").not.toContain("only a model on this machine");
    expect(chip.getAttribute("title")).toContain("fixed question");
  });

  it("says in one visible line why it asks and what Start clean does, with no hover needed", async () => {
    reads = [["notes"]];
    render(<PrivateChip session="s1" />);
    const why = await screen.findByTestId("private-why");
    expect(why.textContent).toMatch(/^It read your notes or mail, so /);
    expect(why.textContent, "the owner's own notes are not from outside").not.toMatch(/outside/);
    expect(why.textContent).toMatch(/asks before it writes or sends/);
    expect(why.textContent).toMatch(/Start clean drops that/);
    expect(why.getAttribute("title"), "the reason is not left to a tooltip").toBeNull();
    expect(why.closest("[data-testid=private-chip]")).toBeNull();
  });

  it("names everything it read in that line, each code in plain words", async () => {
    reads = [["notes", "shell", "connector:github"]];
    render(<PrivateChip session="s1" />);
    expect((await screen.findByTestId("private-why")).textContent).toMatch(/^It read your notes or mail, a shell's output and the github connector, so /);
  });

  it("says in plain words that a search found the owner's notes, alone or beside another read", async () => {
    reads = [["recalled"]];
    const view = render(<PrivateChip session="s1" />);
    expect((await screen.findByTestId("private-why")).textContent).toMatch(/^It read notes of yours that a search found, so it asks /);
    expect(screen.getByTestId("private-chip").getAttribute("title")).toMatch(/^Private: this chat read notes of yours that a search found\. /);
    view.unmount();
    reads = [["recalled", "shell"]];
    render(<PrivateChip session="s1" />);
    expect((await screen.findByTestId("private-why")).textContent).toMatch(/^It read notes of yours that a search found and a shell's output, so /);
  });

  it("offers Start clean in words that hold for a chat that read only the owner's notes", async () => {
    reads = [["notes"]];
    render(<PrivateChip session="s1" />);
    const tip = (await screen.findByRole("button", { name: "Start clean" })).getAttribute("title");
    expect(tip).toMatch(/^Drops what this chat has read, /);
    expect(tip).not.toMatch(/outside|pages/);
  });

  it("says it cannot tell what was read when the record of it is lost, and never that Start clean would drop that", async () => {
    reads = [["record_lost"]];
    render(<PrivateChip session="s1" />);
    const why = (await screen.findByTestId("private-why")).textContent;
    const tip = screen.getByTestId("private-chip").getAttribute("title");
    for (const said of [why, tip]) {
      expect(said).toMatch(/record of what this chat read could not be trusted/);
      expect(said).toMatch(/until the gateway restarts/);
      expect(said).not.toMatch(/taint ledger|Start clean/);
    }
  });

  it("is read again when the approvals revision moves, so a Start clean from elsewhere clears it", async () => {
    mocks.approvals.revision = "";
    reads = [["notes"], []];
    const view = render(<PrivateChip session="s1" />);
    await screen.findByTestId("private-chip");
    mocks.approvals.revision = "a2";
    view.rerender(<PrivateChip session="s1" />);
    await waitFor(() => expect(screen.queryByTestId("private-chip")).toBeNull());
  });

  it("starts the chat clean from the chip, and is gone once the sentinel says nothing private is held", async () => {
    reads = [["notes"], []];
    const onClean = vi.fn();
    render(<PrivateChip session="s1" onClean={onClean} />);
    fireEvent.click(await screen.findByRole("button", { name: "Start clean" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/sessions/s1/start-clean", { method: "POST" }));
    await waitFor(() => expect(screen.queryByTestId("private-chip")).toBeNull());
    expect(onClean).toHaveBeenCalled();
  });

  it("does not keep the old sources on screen when the read after a Start clean fails", async () => {
    reads = [["notes"], new Error("the sentinel did not answer")];
    render(<PrivateChip session="s1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Start clean" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/sessions/s1/start-clean", { method: "POST" }));
    await waitFor(() => expect(screen.queryByTestId("private-chip")).toBeNull());
  });

  it("words every code the contract lists, and none of them shows as a code", async () => {
    const { sources } = JSON.parse(readFileSync("../contracts/private-sources.vectors.json", "utf8")) as { sources: { code: string; chip: string }[] };
    expect(sources.length, "the contract lists the codes the sentinel sends").toBeGreaterThan(3);
    for (const { code, chip } of sources) {
      reads = [[code]];
      const view = render(<PrivateChip session="s1" />);
      const said = (await screen.findByTestId("private-why")).textContent ?? "";
      expect(said.toLowerCase(), code).toContain(chip.toLowerCase());
      expect(`${said} ${screen.getByTestId("private-chip").getAttribute("title")}`, code).not.toMatch(/record_lost|connector:|recalled/);
      view.unmount();
    }
  });

  it("draws a code it does not know as something private, never as the code", async () => {
    reads = [["from_a_newer_sentinel"]];
    render(<PrivateChip session="s1" />);
    expect((await screen.findByTestId("private-why")).textContent).toMatch(/^It read something private, so it asks /);
  });

  it("draws nothing for a chat that read nothing private, or when the sentinel could not be asked", async () => {
    for (const answer of [[], null]) {
      reads = [answer];
      const view = render(<PrivateChip session="s1" />);
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/sessions/s1/private"));
      expect(screen.queryByTestId("private-chip")).toBeNull();
      view.unmount();
      mocks.api.mockClear();
    }
  });
});
