/* The plugin page's One MCP screen (`docs/specs/basics-1.md`, B): the On/Off switch in the head (`PUT /plugins/{name}/switch`), Restart on the Room card
 * (`POST /plugins/{name}/restart`) and Try now on a refusal that is a rest (`POST /plugins/{name}/try-now`). The page draws what the server answers: the switch is
 * the page's read of `on`, so it moves only when the page has read again. */

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../src/kernel/lib/api";
import Plugins from "../src/surfaces/plugins/Plugins";
import { restsUntil } from "../src/surfaces/plugins/Refused";
import { FILESYSTEM, posts, puts, serve } from "./plugin-detail-world";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

function open(name = "filesystem") {
  return render(
    <MemoryRouter initialEntries={[`/plugins/${name}?tools`]}>
      <Routes><Route path="/plugins/*" element={<Plugins />} /></Routes>
    </MemoryRouter>);
}

const toggle = () => screen.findByTestId("plugin-switch");
const postureOf = (name: string) => within(screen.getByRole("radiogroup", { name: `${name}: what happens when it is called` }));
const checkedOf = (name: string) => ["Allow", "Ask", "Off"].filter((p) => postureOf(name).getByRole("radio", { name: p }).getAttribute("aria-checked") === "true");

beforeEach(() => {
  mocks.api.mockReset();
});

describe("the On/Off switch", () => {
  it("is On while any tool is on, named for its connector, and says nothing until it is tapped", async () => {
    serve(mocks.api);
    open();
    const sw = await toggle();
    expect(sw.getAttribute("aria-checked")).toBe("true");
    expect(sw.getAttribute("aria-label")).toBe("Filesystem: its tools, on or off");
    expect(sw.textContent).toBe("Tools on");
    expect(puts(mocks.api)).toEqual([]);
  });

  it("Off sends the one write, and the page then reads Off with every tool Off", async () => {
    const world = serve(mocks.api);
    open();
    fireEvent.click(await toggle());
    await waitFor(() => expect((screen.getByTestId("plugin-switch")).getAttribute("aria-checked")).toBe("false"));
    expect(puts(mocks.api).map(([path, init]) => [path, (init as { body: unknown }).body])).toEqual([["/plugins/filesystem/switch", { on: false }]]);
    expect(screen.getByTestId("plugin-switch").textContent).toBe("Tools off");
    expect(world.now.tools.every((t) => t.posture === "off")).toBe(true);
    expect(checkedOf("read_text_file")).toEqual(["Off"]);
    expect(checkedOf("write_file")).toEqual(["Off"]);
  });

  it("On after Off puts each tool back where it stood", async () => {
    serve(mocks.api);
    open();
    fireEvent.click(await toggle());
    await waitFor(() => expect(screen.getByTestId("plugin-switch").getAttribute("aria-checked")).toBe("false"));
    fireEvent.click(screen.getByTestId("plugin-switch"));
    await waitFor(() => expect(screen.getByTestId("plugin-switch").getAttribute("aria-checked")).toBe("true"));
    expect(puts(mocks.api).map(([, init]) => (init as { body: unknown }).body)).toEqual([{ on: false }, { on: true }]);
    expect(checkedOf("read_text_file")).toEqual(["Allow"]);
    expect(checkedOf("write_file")).toEqual(["Ask"]);
  });

  it("says what the server says of a room it left to finish, and that sentence goes with the next tap", async () => {
    const left = "1 running room was left to finish its call; the next call starts a fresh one.";
    serve(mocks.api, FILESYSTEM, { switch: () => Promise.resolve({ on: false, tools: {}, says: left }) });
    open();
    fireEvent.click(await toggle());
    expect(await screen.findByText(left)).toBeTruthy();
    fireEvent.click(screen.getByTestId("plugin-switch"));
    await waitFor(() => expect(screen.queryByText(left)).toBeNull());
  });

  it("holds while the write is in flight: a second tap does not send a second write", async () => {
    let answer: (v: unknown) => void = () => {};
    serve(mocks.api, FILESYSTEM, { switch: () => new Promise((resolve) => { answer = resolve; }) });
    open();
    const sw = await toggle();
    fireEvent.click(sw);
    await waitFor(() => expect((screen.getByTestId("plugin-switch") as HTMLButtonElement).disabled).toBe(true));
    fireEvent.click(screen.getByTestId("plugin-switch"));
    expect(puts(mocks.api).length).toBe(1);
    answer({ on: false, tools: {}, says: "" });
    await waitFor(() => expect((screen.getByTestId("plugin-switch") as HTMLButtonElement).disabled).toBe(false));
  });

  it("says a refused write in words, and stays where the page reads it", async () => {
    serve(mocks.api, FILESYSTEM, { switch: () => Promise.reject(new ApiError(503, "the policy folder could not be written", "state")) });
    open();
    fireEvent.click(await toggle());
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("Not switched off — the policy folder could not be written");
    expect(screen.getByTestId("plugin-switch").getAttribute("aria-checked")).toBe("true");
  });

  it("says a cancelled password sheet as the act that was not done", async () => {
    serve(mocks.api, FILESYSTEM, { switch: () => Promise.reject(Object.assign(new ApiError(403, "Turn Filesystem's tools back on", "presence_required"), { declined: true })) });
    open();
    fireEvent.click(await toggle());
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("Not saved: you cancelled “Turn Filesystem's tools back on”.");
  });
});

describe("Restart on the Room card", () => {
  const card = async () => within((await screen.findByRole("heading", { level: 3, name: "Room" })).closest("section") as HTMLElement);

  it("posts the connector's restart, says one room was stopped and reads the rooms again", async () => {
    serve(mocks.api, FILESYSTEM, { restart: () => Promise.resolve({ stopped: 1, busy: 0, says: "" }) });
    open();
    const room = await card();
    const before = mocks.api.mock.calls.filter(([path]) => path === "/rooms").length;
    fireEvent.click(room.getByRole("button", { name: "Restart filesystem's room" }));
    expect(await room.findByText("Its room was stopped; the next call starts a fresh one.")).toBeTruthy();
    expect(posts(mocks.api).map(([path]) => path)).toEqual(["/plugins/filesystem/restart"]);
    await waitFor(() => expect(mocks.api.mock.calls.filter(([path]) => path === "/rooms").length).toBeGreaterThan(before));
  });

  it("says the broker's own sentence for a room it left to finish a call", async () => {
    const left = "1 running room was left to finish its call; the next call starts a fresh one.";
    serve(mocks.api, FILESYSTEM, { restart: () => Promise.resolve({ stopped: 0, busy: 1, says: left }) });
    open();
    const room = await card();
    fireEvent.click(room.getByRole("button", { name: "Restart filesystem's room" }));
    expect(await room.findByText(left)).toBeTruthy();
  });

  it("says plainly that no room was running", async () => {
    serve(mocks.api);
    open();
    const room = await card();
    fireEvent.click(room.getByRole("button", { name: "Restart filesystem's room" }));
    expect(await room.findByText("No room was running; the next call starts one.")).toBeTruthy();
  });

  it("says a broker that could not be asked, as a failure", async () => {
    serve(mocks.api, FILESYSTEM, { restart: () => Promise.reject(new ApiError(503, "The rooms broker could not be asked to stop its rooms: down", "rooms_unreachable")) });
    open();
    const room = await card();
    fireEvent.click(room.getByRole("button", { name: "Restart filesystem's room" }));
    expect((await room.findByRole("alert")).textContent).toBe("Not restarted — The rooms broker could not be asked to stop its rooms: down");
  });

  it("is not offered for a connector that is not installed", async () => {
    serve(mocks.api, { ...FILESYSTEM, state: "off" } as never);
    open();
    const room = await card();
    expect(room.queryByRole("button", { name: /^Restart/ })).toBeNull();
  });
});

describe("Try now on a refusal that is a rest", () => {
  const AT = 1_787_000_000_250;
  const UNTIL = 1_787_000_300;
  const SENTENCE = "Filesystem keeps failing to start; it rests until 14:05. Try now on its page.";
  const resting = (over: Record<string, unknown> = {}) => ({ ...FILESYSTEM, last_refusal: { at: AT, code: "resting", sentence: SENTENCE, until: UNTIL, ...over } });
  const refusal = async () => within((await screen.findByRole("heading", { level: 2, name: "Its last start was refused" })).closest("section") as HTMLElement);

  it("says the broker's sentence, the time in the browser's clock and offers Try now", async () => {
    serve(mocks.api, resting());
    open();
    const card = await refusal();
    expect(card.getByText(SENTENCE)).toBeTruthy();
    expect(card.getByText(restsUntil(UNTIL))).toBeTruthy();
    expect(restsUntil(UNTIL)).toMatch(/^Rests until .*\d.*\.$/);
    expect(card.getByRole("button", { name: "Try filesystem now" }).textContent).toBe("Try now");
  });

  it("posts the connector's try-now and reads the page again, where the refusal is gone", async () => {
    const world = serve(mocks.api, resting());
    open();
    const card = await refusal();
    world.detail = () => Promise.resolve({ ...structuredClone(FILESYSTEM), on: true });
    fireEvent.click(card.getByRole("button", { name: "Try filesystem now" }));
    await waitFor(() => expect(screen.queryByRole("heading", { level: 2, name: "Its last start was refused" })).toBeNull());
    expect(posts(mocks.api).map(([path]) => path)).toEqual(["/plugins/filesystem/try-now"]);
  });

  it("says a failed try as a failure and keeps the card", async () => {
    serve(mocks.api, resting(), { tryNow: () => Promise.reject(new ApiError(503, "The rooms broker could not be asked to try again: down", "rooms_unreachable")) });
    open();
    const card = await refusal();
    fireEvent.click(card.getByRole("button", { name: "Try filesystem now" }));
    expect((await card.findByRole("alert")).textContent).toBe("Not tried — The rooms broker could not be asked to try again: down");
  });

  it("has no Try now on a refusal that is not a rest, nor on a rest the broker sent no time for", async () => {
    serve(mocks.api, resting({ code: "mount_system", sentence: "folder refused", until: undefined }));
    const first = open();
    expect(await refusal()).toBeTruthy();
    expect(screen.queryByRole("button", { name: /now$/ })).toBeNull();
    first.unmount();
    mocks.api.mockReset();
    serve(mocks.api, resting({ until: undefined }));
    open();
    expect(await refusal()).toBeTruthy();
    expect(screen.queryByRole("button", { name: /now$/ })).toBeNull();
  });
});
