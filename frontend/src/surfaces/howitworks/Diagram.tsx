/* The architecture drawing: the agent has no keys and no network, every call goes through the sentinel, then the broker, into a sealed room per plugin that can reach only its
 * listed hosts; keys stay in the vault; web search and fetch run at the edge and a toolless page reader hands the agent a capped answer. The boxes and the lines between them are
 * the product's fixed shape. What changes is drawn from what is installed: a room for EVERY plugin, the drawing growing to hold them, each with what its plugin's Access card
 * lists (`kernel/lib/reach.ts`): a public host in the hue of what leaves, a host of your own network in the hue of what stays, and "none · offline" only for a room that reaches
 * neither. A room that runs is marked; an empty install draws a dashed place where its rooms would be. */
import type { ReactNode } from "react";

import type { Reach } from "../../kernel/lib/reach";
import { visible } from "../../kernel/lib/visible";

/** A model's name at the width of its box, saying that it was cut. */
const clip = (name: string) => (name.length > 12 ? `${name.slice(0, 11)}…` : name);

export type DiagramRoom = { title: string; reach: Reach[]; running: boolean };

const Marker = ({ id, color }: { id: string; color: string }) => (
  <marker id={id} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L8 4L0 8z" style={{ fill: color }} /></marker>
);
const Line = ({ d, cls = "", mk = "dg-ah" }: { d: string; cls?: string; mk?: string }) => <path className={`ln ${cls}`} d={d} markerEnd={`url(#${mk})`} />;
function Box({ x, y, w, h, t, s, cls = "" }: { x: number; y: number; w: number; h: number; t: string; s?: string; cls?: string }): ReactNode {
  return (<>
    <rect className={`box ${cls}`} x={x} y={y} width={w} height={h} rx={12} />
    <text x={x + 14} y={y + 25}>{t}</text>
    {s ? <text className="s" x={x + 14} y={y + 43}>{s}</text> : null}
  </>);
}

const RY = (i: number) => 168 + i * 54;
const RC = (i: number) => RY(i) + 21;
/** The lowest a room's column ends while it holds five rooms or fewer: the fixed boxes on the left end above it. */
const FLOOR = RY(4) + 42;

/** The places a room's line names: two at most, the second saying how many more there are when it cannot name them all. */
function named(reach: Reach[]): { text: string; lan: boolean; more?: true }[] {
  if (reach.length <= 2) return reach.map((r) => ({ text: r.host, lan: r.lan }));
  return [{ text: reach[0]!.host, lan: reach[0]!.lan }, { text: `and ${reach.length - 1} more`, lan: reach.slice(1).every((r) => r.lan), more: true }];
}

export function Diagram({ rooms, models }: { rooms: DiagramRoom[]; models: string[] }) {
  const drawn = rooms;
  /* THE DRAWING GROWS WITH THE ROOMS: the caption sits under the last room and the machine's zone holds it. */
  const bottom = Math.max(FLOOR, drawn.length ? RY(drawn.length - 1) + 42 : FLOOR);
  const caption = bottom + 26;
  const zoneEnd = Math.max(506, caption + 39);
  return (
    <svg className="dg" viewBox={`0 0 1000 ${zoneEnd + 14}`} role="img" aria-labelledby="dg-t dg-d">
      <title id="dg-t">OpenAssist architecture</title>
      <desc id="dg-d">The agent has no keys and no network. Every call goes through the sentinel, then the broker, into a sealed room per connector that can reach only its listed hosts. Keys stay in the vault. Web search and fetch run at the edge, and a toolless page reader hands the agent a capped answer.</desc>
      <defs>
        <Marker id="dg-ah" color="var(--fg-dimmer)" /><Marker id="dg-aha" color="var(--brand)" />
        <Marker id="dg-ahh" color="var(--here)" /><Marker id="dg-ahs" color="var(--sent)" />
      </defs>
      <rect className="box zone" x={140} y={14} width={640} height={zoneEnd - 14} rx={18} />
      <text className="z" x={160} y={zoneEnd - 14}>This machine</text>
      <text className="z" x={806} y={150}>Listed hosts</text>
      <Box x={16} y={70} w={104} h={62} t="You" s="browser, phone" />
      <Box x={170} y={62} w={180} h={78} t="Agent" s="no keys · no network" cls="ac" />
      <Box x={392} y={62} w={170} h={78} t="Sentinel" s="decides every call" cls="ac" />
      <Box x={604} y={62} w={152} h={78} t="Broker" s="starts rooms, relays" />
      <Line d="M120 101 H166" cls="ac" mk="dg-aha" /><Line d="M350 101 H388" cls="ac" mk="dg-aha" /><Line d="M562 101 H600" cls="ac" mk="dg-aha" />
      <path className="ln no" d="M215 62 V44" />
      <g transform="translate(215 38)"><path className="x" d="M-5 -5L5 5M5 -5L-5 5" /></g>
      <text className="s" x={228} y={42} style={{ fill: "var(--stop)" }}>no route out</text>
      {drawn.length ? drawn.map((room, i) => (
        <g key={`${room.title}:${i}`}>
          <rect className={`box room ${room.running ? "on" : ""}`} x={604} y={RY(i)} width={152} height={42} rx={10} />
          {room.running ? <circle className="dot" cx={620} cy={RC(i)} r={3.5} /> : null}
          <text x={room.running ? 632 : 618} y={RC(i) + 4.5} style={{ fontSize: "12.5px" }}>{visible(room.title).slice(0, 18)}</text>
        </g>
      )) : (
        <g><rect className="box zone" x={604} y={RY(0)} width={152} height={42} rx={10} /><text className="s" x={618} y={RC(0) + 4}>no connector installed</text></g>
      )}
      <text className="s" x={604} y={caption}>each connector: its own sealed box,</text>
      <text className="s" x={604} y={caption + 15}>only its listed hosts</text>
      <Line d="M680 140 V164" />
      {drawn.flatMap((room, i) => (room.reach.length ? named(room.reach) : [null]).map((host, j, all) => {
        const y = RC(i) + (all.length === 2 ? (j ? 10 : -10) : 0);
        return host ? (
          <g key={`${i}:${j}`}>
            <text className={host.more ? "s" : "h"} x={806} y={y + 4}>{host.more ? host.text : visible(host.text).slice(0, 34)}</text>
            <Line d={`M756 ${RC(i)} C776 ${RC(i)} 780 ${y} 800 ${y}`} cls={host.lan ? "hr" : "sn"} mk={host.lan ? "dg-ahh" : "dg-ahs"} />
          </g>
        ) : (
          <g key={`${i}:none`}>
            <text className="h" x={806} y={RC(i) + 4}>none · offline</text>
            <path className="ln" d={`M756 ${RC(i)} H798`} strokeDasharray="2 3" />
          </g>
        );
      }))}
      <Box x={214} y={196} w={136} h={70} t="Edge" s="search and fetch" cls="sn" />
      <Box x={392} y={196} w={170} h={70} t="Page reader" s="toolless, local" cls="hr" />
      <Line d="M282 140 V192" cls="sn" mk="dg-ahs" /><Line d="M350 231 H388" cls="sn" mk="dg-ahs" />
      <path className="ln ac" d="M392 214 H372 V124 H354" markerEnd="url(#dg-aha)" />
      <text className="s" x={404} y={286} style={{ fill: "var(--brand)" }}>↑ capped answer only</text>
      <Box x={16} y={196} w={104} h={70} t="Web pages" s="untrusted" cls="sn" />
      <Line d="M214 231 H124" cls="sn" mk="dg-ahs" />
      <Box x={170} y={330} w={180} h={62} t="Model lane" s="calls providers with keys" />
      <Line d="M190 140 V326" />
      <Box x={392} y={330} w={170} h={62} t="Vault" s="keys live here only" cls="hr" />
      <path className="ln hr" d="M392 361 H354" strokeDasharray="3 3" markerEnd="url(#dg-ahh)" />
      <path className="ln hr" d="M562 361 H600" strokeDasharray="3 3" markerEnd="url(#dg-ahh)" />
      <text className="s" x={406} y={412}>one key per room, as a file</text>
      <rect className="box sn" x={16} y={322} width={104} height={96} rx={12} />
      <text x={30} y={346}>Models</text>
      {models.slice(0, 3).map((name, i) => <text key={name} className="h" x={30} y={366 + i * 16} style={{ fontSize: "10px" }}>{clip(visible(name))}</text>)}
      <Line d="M170 361 H124" cls="sn" mk="dg-ahs" />
    </svg>
  );
}
