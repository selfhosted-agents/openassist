"""The run pipeline: execution and its lifecycle, plus the run-time state the loop owns.

Not the agent's own turn (`core.agent`), model choice (`core.inference`) or a run's record (`core.runs`).
Import-free on purpose: consumers import submodules by full path.
"""

__all__ = [
    "bootstrap", "compacting", "contextpin", "executors", "frames", "hold", "mode", "nudge",
    "nudge_receipt", "outcome", "presenter", "progress", "reap", "relay", "replay", "replyfigures",
    "resume", "resume_retry", "route_gate", "run", "runbus", "threadorigin", "toolflag",
]
