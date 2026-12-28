"""The OpenAssist control plane: a namespace, not a feature.

`__version__` stays `0.1.0`, and `core/version.py` treats that literal as no answer: a release's version is its
git tag, which the image build passes in as `OPENASSIST_VERSION` (`docs/maintainers/releasing.md`); a checkout
falls through to `git describe`. This file holds only the pycache plumbing and the version line.
"""

__all__ = [
    "agent", "api", "cell", "chat", "cli", "clients", "config", "cost", "datadir", "db",
    "inference", "jobs", "memory", "obs", "profile", "proposals", "runs", "runtime", "security",
    "sessions", "settings", "skills", "tools", "types", "util", "version",
]

__version__ = "0.1.0"

import os as _os
import sys as _sys

# Bytecode caches go under `~/.openassist/data/.cache/pycache`, not beside every package: the
# checkout is source only. An operator who set the variable wins.
if _sys.pycache_prefix is None and not _os.environ.get("PYTHONPYCACHEPREFIX"):
    _sys.pycache_prefix = _os.path.join(
        _os.path.expanduser("~/.openassist"), "data", ".cache", "pycache")
