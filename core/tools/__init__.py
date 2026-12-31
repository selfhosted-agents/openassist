"""Tool admission and the catalog of what a model may call.

`registry` is the tool record and the built-ins; `catalog` the built-in tool words; `mcp`/`mcp_session` offer
and call the store's plugins; `discovery`/`bm25` find a plugin tool when there are too many; `folders` the
folders a plugin holds; `watchread`/`tapped` run one plugin call for a watch rule or a tap; `outputfilter`
strips codes and sign-in links; `coerce` fits a call's arguments to its schema; `doing` words a running call for the mark;
`overlay`/`rolelevers`/`settingtypes` are the levers a setting persists through. What a built-in DOES once
admitted is `core.agent.toolbox`'s. Import-free: consumers import submodules by full path.
"""

__all__ = [
    "bm25", "catalog", "coerce", "discovery", "doing", "folders", "mcp", "mcp_session", "outputfilter", "overlay", "registry", "rolelevers", "settingtypes", "tapped", "watchread",
]
