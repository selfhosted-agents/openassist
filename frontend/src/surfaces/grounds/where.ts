/* Where a piece of work is, from what the run has recorded and nothing else. Pure, so a figure's place can be tested without a screen.
 *
 * A step is stored when it finishes, so this is the last place the run touched, and the words say "Last" where that matters. A card waiting
 * on the owner outranks every step: the figure stands at the gate. A refused call is the sentinel working, so it stands at the gate too.
 * Nothing is guessed: a run with no steps yet is at home, starting. */
import type { Approval, TraceStep } from "../../contract/wire";
import { askTitle } from "../../kernel/lib/askTitle";
import { isRefusal } from "../../kernel/lib/calls";
import { pluginName, pluginOf, shortTool, type Named } from "../../kernel/lib/pluginName";
import type { Row } from "../../kernel/lib/trayitems";

export type PlaceId = "chats" | "memory" | "tasks" | "vault" | "box" | "gate" | `room:${string}`;
export type Tone = "run" | "wait" | "stop";
export type Spot = { place: PlaceId; doing: string; tone: Tone };

const IN_MEMORY = new Set(["memory_search", "memory_read", "memory_write", "memory_edit_head", "delete_note", "move_note", "recall_output"]);
const IN_TASKS = new Set(["run_job", "create_standing_task", "spawn", "join"]);
const AT_HOME = new Set(["system_state", "history_read", "load_skill", "save_report"]);

/** Where a run starts and comes back to. */
export const homeOf = (row: Pick<Row, "kind" | "session">): PlaceId => (row.kind === "job" || (row.kind === "child" && !row.session) ? "tasks" : "chats");

function toolPlace(tool: string, home: PlaceId, rooms: readonly Named[]): PlaceId {
  const plugin = pluginOf(tool);
  if (plugin) return rooms.some((room) => room.name === plugin) ? `room:${plugin}` : "box";
  if (IN_MEMORY.has(tool)) return "memory";
  if (IN_TASKS.has(tool)) return "tasks";
  return AT_HOME.has(tool) ? home : "box";
}

function toolWords(tool: string, place: PlaceId, rooms: readonly Named[]): string {
  const plugin = pluginOf(tool);
  const name = shortTool(tool, plugin);
  return plugin ? `${name} in ${pluginName(plugin, rooms)}` : place === "box" ? `${name} in the Box` : name;
}

export function whereOf(row: Row, steps: readonly TraceStep[], card: Approval | undefined, rooms: readonly Named[]): Spot {
  const home = homeOf(row);
  if (row.group === "needs") {
    if (!card) return { place: home, doing: "Waiting for you to read its plan", tone: "wait" };
    const said = askTitle(card, rooms, card.plain ?? "");
    return { place: "gate", doing: `Waiting for you: ${said}`, tone: "wait" };
  }
  for (let at = steps.length - 1; at >= 0; at--) {
    const step = steps[at];
    if (!step) continue;
    switch (step.kind) {
      case "tool_call": {
        const place = toolPlace(step.tool, home, rooms);
        if (isRefusal(step)) return { place: "gate", doing: `Refused: ${toolWords(step.tool, place, rooms)}`, tone: "stop" };
        return { place, doing: `Last: ${toolWords(step.tool, place, rooms)}`, tone: "run" };
      }
      case "memory": return { place: "memory", doing: `Last: read ${step.count === 1 ? "1 memory" : `${step.count} memories`}`, tone: "run" };
      case "model_call": case "model_skip": case "thinking": return { place: home, doing: "Thinking", tone: "run" };
      case "answer": return { place: home, doing: "Answering", tone: "run" };
      case "prompt": break;
    }
  }
  return { place: home, doing: "Starting", tone: "run" };
}
