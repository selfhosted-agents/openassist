/* A host of the owner's own network, as the install card and the plugin's page draw it:
 * the home mark, the name, the one address and port it is pinned to, and how it is spoken to. Only the room of this plugin reaches it, and only at this
 * address; the note under the rows says so once. A plain line over `http` says it is not encrypted; neither is drawn in the colour of a refusal, which is
 * for what failed. */
import { useEffect, useState } from "react";

import type { LanEntry } from "../../contract/wire";
import { Icon } from "../../kernel/ui/Icon";
import { Shown } from "../../kernel/ui/Shown";

/** `192.0.2.10:8443` as it is typed; an IPv6 address is bracketed. */
export function addressOf(entry: LanEntry): string {
  return entry.address.includes(":") ? `[${entry.address}]:${entry.port}` : `${entry.address}:${entry.port}`;
}

/** The fingerprint a pinned certificate is read in: `ab:cd:...`. */
export function fingerprint(pin: string): string {
  return (pin.replace(/^sha256:/, "").match(/../g) ?? []).join(":");
}

/** The fingerprint of a CA the card names, worked out here from its PEM (the sha256 of its DER, as `ssl` and `openssl x509 -fingerprint` give it), since the wire carries the certificate itself. */
export function useCaFingerprint(pem: string): string {
  const [shown, setShown] = useState("");
  useEffect(() => {
    let live = true;
    const body = pem.replace(/-----[A-Z ]+-----|\s+/g, "");
    try {
      const der = Uint8Array.from(atob(body), (c) => c.charCodeAt(0));
      void crypto.subtle.digest("SHA-256", der).then((hash) => {
        if (live) setShown(fingerprint(Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, "0")).join("")));
      });
    } catch {
      setShown("");
    }
    return () => { live = false; };
  }, [pem]);
  return shown;
}

function CaLine({ pem }: { pem: string }) {
  const shown = useCaFingerprint(pem);
  return <>{"the host's certificate must be issued by the CA with this fingerprint: "}<Shown text={shown || "(working it out)"} /></>;
}

export const LAN_NOTE = "On your own network. Only this connector's sandbox reaches it, only at this address, and each start of its sandbox is recorded in the sandboxes log.";
export const CLEAR_WORDS = "unencrypted across your network";

/** The certificate each host must present, host by host: the install card draws it under its host (an approval shows what it pins), a plugin's page one fold
 *  down, under Technical details (`Source.tsx`). */
export function LanPins({ entries }: { entries: LanEntry[] }) {
  return (
    <ul aria-label="certificates" className="m-0 flex list-none flex-col gap-1.5 p-0">
      {entries.map((e) => (
        <li key={e.host} className="font-mono text-meta text-fg-dim break-all">
          <Shown text={e.host} />{": "}
          {e.tls?.pin ? <>{"must present the certificate with this fingerprint: "}<Shown text={fingerprint(e.tls.pin)} /></> : e.tls?.ca ? <CaLine pem={e.tls.ca} /> : null}
        </li>
      ))}
    </ul>
  );
}

/** `pins: false` leaves each host's certificate line out, for a page that keeps it under Technical details (`LanPins`). */
export function LanRows({ entries, label = "your network", pins = true }: { entries: LanEntry[]; label?: string; pins?: boolean }) {
  return (
    <div className="flex flex-col gap-1">
      <ul aria-label={label} className="m-0 flex list-none flex-col gap-2 p-0">
        {entries.map((e) => (
          <li key={e.host} className="min-w-0">
            <p className="m-0 flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono text-meta text-fg [overflow-wrap:anywhere]">
              <Icon name="home" size={14} className="shrink-0 text-fg-dim" />
              <span className="min-w-0"><Shown text={e.host} /></span>
              <span className="text-fg-dim"><Shown text={addressOf(e)} /></span>
              <span className="font-sans text-fg-dim">{e.scheme === "http" ? CLEAR_WORDS : e.scheme}</span>
            </p>
            {!pins ? null : e.tls?.pin ? (
              <p className="m-0 mt-1 pl-[22px] font-mono text-meta text-fg-dim break-all">
                {"checked at each start, the host's certificate must have this fingerprint: "}<Shown text={fingerprint(e.tls.pin)} />
              </p>
            ) : e.tls?.ca ? (
              <p className="m-0 mt-1 pl-[22px] font-mono text-meta text-fg-dim break-all"><CaLine pem={e.tls.ca} /></p>
            ) : null}
          </li>
        ))}
      </ul>
      <p className="m-0 text-meta text-fg-dimmer">{LAN_NOTE}</p>
    </div>
  );
}
