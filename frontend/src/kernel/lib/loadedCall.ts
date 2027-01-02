/* A CALL THAT ONLY LOADED A TOOL IS NOT A CALL THAT RAN.
 *
 * The loop holds back some of a plugin's tools when there are many (`core/tools/discovery.py`). A model that calls one it was not shown gets it loaded and is asked to
 * call it again; the row that leaves has `outcome: "loaded"` (`core/outcome.py`), because nothing ran and the sentinel was never asked. It is
 * no failure, no refusal and no card, and no surface counts it as a tool used: the call that follows is the one that did something.
 */
/** Is this `tool_call` row one that only loaded its tool? */
export const isLoaded = (row: { outcome?: string | null }): boolean => row.outcome === "loaded";
