/* Plugins — what is installed, tool by tool, and the way to add one. LIVE: one `GET /plugins`, whose
 * rows carry the tier, the state and the counts the console and the sentinel agree on; this screen
 * draws those and composes none. Adding is the Marketplace's (`/plugins/marketplace`, the one add page), and starts an install, whose
 * page is `/plugins/install/<job>`. A plugin's own page is `/plugins/<name>` (`PluginDetail`).
 *
 * Plugins is the door Extensions was: `/extensions/*` lands here (`kernel/shell/routes.ts`). */
import { Navigate, Route, Routes, useLocation, useSearchParams } from "react-router-dom";
import { useState, type ReactNode } from "react";

import { api } from "../../kernel/lib/api";
import { useSpaces } from "../../kernel/lib/spaces";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { Button, Page } from "../../kernel/ui/kit";
import { Empty, Loaded } from "../../kernel/ui/State";
import { Toast } from "../../kernel/ui/Toast";
import { SetUpOnComputer } from "../../kernel/ui/SetUpOnComputer";
import { SubNav } from "../../kernel/ui/SubNav";
import { MARKET } from "./again";
import Marketplace from "./Marketplace";
import InstallPage from "./InstallPage";
import PluginDetail from "./PluginDetail";
import { PluginRow, remember } from "./PluginRow";
import { roomState } from "./State";
import { useRooms } from "../../kernel/lib/rooms";
import type { Plugin } from "./types";

const SUBTITLE = "Tools from community MCP servers, packages and skills. Each runs in its own sandbox.";

/* Addresses under `/plugins` that are a word of the API and no plugin's name (`GET /plugins/checked`, `GET /plugins/resolve`, `GET /plugins/registry`, `POST /plugins/install`).
   One of them must never reach `:name`, whose read of it would be a list or a refusal and not a plugin; it lands on the list. `add` and `marketplace` are pages of this door,
   declared before `:name`, and every word here is reserved as a plugin's name in the console too (`block.RESERVED`), so none of them can hide a plugin. */
const RESERVED = ["checked", "install", "resolve", "registry"];

/** `/plugins/add`, the old add page, is the Marketplace now: what its address carried is carried over, a registry name as the search's words. */
function OldAdd() {
  const params = new URLSearchParams(useSearchParams()[0]);
  const name = params.get("name");
  params.delete("name");
  if (name) params.set("q", name);
  if (params.get("source") === "checked") params.delete("source");
  return <Navigate to={`${MARKET}${params.toString() ? `?${params}` : ""}`} replace />;
}

/** The door's head: the title and the two tabs, Installed with its count and Marketplace (the one place a plugin is found; Add is a page of it). */
export function PluginsHead({ count, tab = "installed", children }: { count?: number; tab?: "installed" | "marketplace"; children: ReactNode }) {
  return (
    <Page title="Connectors" subtitle={SUBTITLE} tabs={false}>
      <div className="flex flex-col gap-gap">
        <SubNav label="Connectors views" items={[
          { id: "installed", label: "Installed", to: "/plugins", badge: count, match: () => tab === "installed" },
          { id: "marketplace", label: "Marketplace", to: "/plugins/marketplace", match: () => tab === "marketplace" },
        ]} />
        {children}
      </div>
    </Page>
  );
}

function PluginList() {
  /* A card filed for an install arrives as an approval, so the list reads again when they move. */
  const approvals = useRevision("approvals");
  const plugins = useResource<Plugin[]>(() => api<Plugin[]>("/plugins").then(remember), [approvals]);
  const spaces = useSpaces();
  const rooms = useRooms();
  /* A plugin that was just removed from its page lands here, and the list says so once. */
  const removed = (useLocation().state as { removed?: string } | null)?.removed;
  const [told, setTold] = useState(false);
  return (
    <PluginsHead count={plugins.data?.length}>
      <SetUpOnComputer to="/plugins/marketplace" what="Adding a connector takes long forms and keys." />
      {removed && !told ? <Toast message={`Removed ${removed}.`} testId="removed-toast" onGone={() => setTold(true)} /> : null}
      <Loaded resource={plugins} read="your connectors" says="Reading your connectors…" skeleton={3} skeletonShape="row" firstRun
        empty={{ title: "No connectors yet.", hint: "Look through the Marketplace, or add one by name, URL or repo.", action: <Button primary to="/plugins/marketplace">Open the Marketplace</Button> }}>
        {(rows) => (<>
          <div className="card overflow-hidden">
            <ul aria-label="connectors" className="m-0 list-none p-0">
              {rows.map((plugin) => (
                <PluginRow key={`${plugin.name}:${plugin.job ?? ""}`} plugin={plugin} spaces={spaces.rows ?? []} room={roomState(rooms.by, plugin.name)} />
              ))}
            </ul>
          </div>
          <p className="m-0 text-meta italic text-fg-dimmer">A connector can serve several spaces. Its switches are the same everywhere.</p>
        </>)}
      </Loaded>
    </PluginsHead>
  );
}

export default function Plugins() {
  return (
    <Routes>
      <Route index element={<PluginList />} />
      <Route path="add" element={<OldAdd />} />
      <Route path="marketplace" element={<Marketplace />} />
      <Route path="discover" element={<Navigate to="/plugins/marketplace" replace />} />
      <Route path="install/:key" element={<InstallPage />} />
      <Route path="vault" element={<Navigate to="/vault" replace />} />
      {RESERVED.map((word) => <Route key={word} path={word} element={<Navigate to="/plugins" replace />} />)}
      <Route path=":name" element={<PluginDetail />} />
      <Route path="*" element={
        <Page title="Connectors" subtitle={SUBTITLE}>
          <Empty title="Nothing at this address." />
        </Page>} />
    </Routes>
  );
}
