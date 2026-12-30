/* `/settings/privacy`, "Privacy and asking": when it asks you before it acts, and what you have already allowed. The levers (`#levers`, "When should it ask me?"), the things you've
 * allowed (`#grants`, revocable here) and, under "Advanced" (`#advanced`), when a card asks for your password (`Reauth`) and, closed until you open it, each plugin's risk level and how isolated its sandbox is. What waits on the
 * Asks rows (the three-lever reading) is not drawn. `Safety` draws the levers and the grants; `PluginAdvanced` the risk levels. */
import { useEffect, useState } from "react";
import { Link, useLocation } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { Fold, Page } from "../../kernel/ui/kit";
import { Loaded } from "../../kernel/ui/State";
import { useAnchor } from "../../kernel/lib/anchor";
import { Section, type SettingsPayload } from "./parts";
import PluginAdvanced from "./PluginAdvanced";
import { ReauthItem } from "./Reauth";
import { Levers, StandingGrants } from "./Safety";
import { useSave } from "./saved";

export default function Privacy() {
  const settings = useResource<SettingsPayload>(() => api<SettingsPayload>("/settings"), []);
  const byKey = new Map((settings.data?.settings || []).map((s) => [s.key, s]));
  const { save, toast } = useSave(settings.reload, byKey);
  const { hash } = useLocation();
  const [open, setOpen] = useState(hash === "#advanced");
  /* An address that names Advanced opens it, also when it is followed from this very page. */
  useEffect(() => { if (hash === "#advanced") setOpen(true); }, [hash]);
  useAnchor(Boolean(settings.data));
  return (
    <Page title="Privacy and asking">
      <div className="flex max-w-[var(--measure)] flex-col gap-8">
        <Loaded resource={settings} skeleton={6}>
          {() => (<>
            <Section id="levers" title="When should it ask me?"><Levers byKey={byKey} save={save} /></Section>
            <Section id="grants" title="Things you've allowed"
              more={<Link to="/activity/permissions" className="text-brand no-underline hover:underline">All permissions</Link>}><StandingGrants /></Section>
            <Section id="advanced" title="Advanced">
              <ReauthItem row={byKey.get("approvals.reauth")} save={save} />
              {/* The plugins are read only once this is open: the fold is closed until someone wants it, and a closed fold asks for nothing. */}
              <Fold label="Connector risk level and isolation" open={open} onOpenChange={setOpen} className="text-ui text-fg-dim">
                <div className="mt-3">{open ? <PluginAdvanced /> : null}</div>
              </Fold>
            </Section>
          </>)}
        </Loaded>
      </div>
      {toast}
    </Page>
  );
}
