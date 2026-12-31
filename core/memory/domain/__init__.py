"""The memory rules that need no disk, database or network to state: claim text, lineage labels,
caps, and the shapes the port passes. Nothing here imports `app/` or `adapters/`; each exception
is a named line in the layers contract in `pyproject.toml`. Strictly typed and linted
(`tests/architecture/strict_packages.json`).
"""

__all__ = [
    "asks", "caps", "changes", "claimedit", "claimid", "claimtext", "claimview", "cut", "fate", "fts", "instruction", "lineage", "memcap",
    "oneoff", "origins", "ownerfacts", "personfile", "recall_score", "secondperson", "shapes", "when",
]
