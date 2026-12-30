/* A `PLUGIN:install` approval as `GET /approvals/{id}` serves it (`core/security/approval_card.card_view`) and the routes the
 * install page calls around it. Every identifier is synthetic. */
import type { Mock } from "vitest";

import type { PluginCard } from "../../src/contract/wire";

export const JOB = "9f3c2a4be1d84c5f8a7b6e0d1c2b3a49";
export const CARD_ID = 41;
export const DIGEST = "f".repeat(64);

export const tool = (name: string, over: Record<string, unknown> = {}) => ({
  name, description: `${name} does one thing.`, direction: "read", default_posture: "allow",
  source: "checked list: read", legs: { private: true, untrusted: false, exfil: false }, ...over,
});

/** A low-tier card for a folder-bound plugin with no host: the shape of the filesystem entry. */
export function card(over: Partial<PluginCard> = {}): PluginCard {
  return {
    name: "folder-reader", version: "1.0.2", source: "checked:folder-reader", publisher: "checked",
    image: { kind: "oci", ref: "mcp/folder-reader", digest: `sha256:${"a".repeat(64)}` },
    tier: "low", tier_reason: "checked list", tier_rule: "checked", inferred: [], hosts: [], services: [], secrets: [],
    capabilities: { memory: "none", files: [{ path: "/data", mode: "ro" }] },
    files: [{ path: "/data", mode: "ro", host_dir: null }],
    tools: [tool("read_file"), tool("list_dir"), tool("write_file", { direction: "write", default_posture: "ask", source: "server: unlabelled" })],
    skills: [],
    can: ["reach no host", "read the folder you pick, shown to it as /data", "offer 3 tools: 2 read, 1 write", "run in its own room"],
    cant: ["reach the network", "hold any secret", "touch your files outside the folder you pick"],
    spec_digest: DIGEST, ...over,
  };
}

/** A medium-tier card for a plugin with one host and one oauth secret: the shape of the Google entry. */
export function hosted(over: Partial<PluginCard> = {}): PluginCard {
  return card({
    name: "mail-bridge", source: "checked:mail-bridge", tier: "medium", files: [],
    hosts: ["api.example.test", "auth.example.test"],
    services: [{ provider: "google", scopes: ["https://scopes.example.test/mail.read", "https://scopes.example.test/mail.send"] }],
    secrets: [{ name: "google-oauth", kind: "oauth", held: false }],
    tools: [tool("search_mail", { legs: { private: true, untrusted: true, exfil: true } }),
            tool("send_mail", { direction: "send", default_posture: "ask", source: "server: unlabelled", legs: { private: true, untrusted: false, exfil: true } })],
    can: ["use google as you, with https://scopes.example.test/mail.read", "reach api.example.test, auth.example.test", "run in its own room"],
    cant: ["reach any other host", "hold any other secret", "touch your files"], ...over,
  });
}

/** The approval row of a card still waiting for its tap. */
export function row(plugin: PluginCard, over: Record<string, unknown> = {}) {
  return {
    id: CARD_ID, trace_id: `plugin-install:${JOB}`, span_id: "route-gate", ns: "maintenance", tool: "plugin", rule: "PLUGIN:install",
    requested_at: 1_700_000_000_000, input_digest: JSON.stringify({ job: JOB, plugin }),
    preview: { kind: "grant", tool: "plugin", derived: true, action: `Install connector ${plugin.name} ${plugin.version}`, plugin,
               card_text: `Install ${plugin.name} ${plugin.version}?` },
    pending: true, actionable: true, decided_at: null, decision: null, content_sha256: "c".repeat(64), preview_verified: true, ...over,
  };
}

/** The same row once decided: the server no longer composes a preview for it, and the card is only in `input_digest`. */
export const decided = (plugin: PluginCard, over: Record<string, unknown> = {}) =>
  row(plugin, { pending: false, actionable: false, preview: null, decided_at: 1_700_000_100_000, decision: "approved", ...over });

export type World = {
  job: () => Promise<unknown>;
  row: () => Promise<unknown>;
  decide: (body: Record<string, unknown>) => Promise<unknown>;
  save: (body: Record<string, unknown>) => Promise<unknown>;
  detail: () => Promise<unknown>;
};

/** Route every call the install page makes to `world`; a call it does not expect rejects, so a stray write fails loudly. */
export function serve(api: Mock, world: Partial<World> & { plugin?: PluginCard } = {}) {
  const plugin = world.plugin ?? card();
  const w: World = {
    job: () => Promise.resolve({ state: "needs_accept", step: "card", card_id: CARD_ID }),
    row: () => Promise.resolve(row(plugin)),
    decide: () => Promise.resolve({ id: CARD_ID, decision: "approved", resumed: false, status: "installed", connect: [],
                                    output: `${plugin.name} is installed, each tool set as its card showed. It is ready to use.` }),
    save: (body) => Promise.resolve({ files: (body.files as Record<string, string>[]).map((f) => ({ ceiling: "ro", ...f })) }),
    detail: () => Promise.resolve({ name: plugin.name, secrets: plugin.secrets }),
    ...world,
  };
  api.mockImplementation((path: string, init?: { method?: string; body?: Record<string, unknown> }) => {
    const method = init?.method ?? "GET";
    if (method === "GET" && path === `/plugins/install/${JOB}`) return w.job();
    if (method === "GET" && path === `/approvals/${CARD_ID}`) return w.row();
    if (method === "POST" && path === `/approvals/${CARD_ID}/decide`) return w.decide(init?.body ?? {});
    if (method === "PUT" && path === `/plugins/${plugin.name}/settings`) return w.save(init?.body ?? {});
    if (method === "GET" && path === `/plugins/${plugin.name}`) return w.detail();
    return Promise.reject(new Error(`unexpected ${method} ${path}`));
  });
}

/** Every call made so far, as `METHOD /path`. */
export const calls = (api: Mock): string[] =>
  api.mock.calls.map(([path, init]) => `${(init as { method?: string } | undefined)?.method ?? "GET"} ${path as string}`);
