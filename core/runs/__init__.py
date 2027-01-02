"""What a run is: its rows on disk, its states, and the stop it can be asked to honour.

`cancel` is the one stop request; `ack` a failed operation's dismissal; `inbox` the owner's messages to a going run; `stopwatch` cuts a call in
flight on a stop and `stopfacts` says what it cut; `capped` a turn at its step limit; `record` the tool-call
sink; `markup` what a model wrote that is not its answer; `states` the run-state words; `notices` a plugin
tool's credential or folder failure; `inflight`/`replay_rows`/`subagent_rows` row shapes for reads and
surfaces; `toolrefused` what makes a tool call "Refused" and the plain reason it carries; `offered` the plugin
tools a turn was offered; `refusal` why a turn was refused; `kept` a failed turn's words; `spacepin` a vouched
run's space; `replycheck` the figures of a finished reply. Starting a run and the bus are `core.agent.loop`'s.
"""

__all__ = ["ack", "cancel", "capped", "inbox", "inflight", "kept", "markup", "notices", "offered", "record", "refusal", "replay_rows", "replycheck", "spacepin", "states", "stopfacts", "stopwatch", "subagent_rows", "toolrefused"]
