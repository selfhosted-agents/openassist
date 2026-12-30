"""Images: the one place the broker pulls, builds and removes them.

`oci` is pulled by digest. `bundled`, `pypi` and `npm` are built from a lock: a lock room (the broker's one-shot,
registry hosts only) writes it, the kind's grammar reads it as data, and the shipped template builds with those
files beside it, so no caller byte is Dockerfile text. Every image ends tagged `openassist-image:<key>`, and only
tagged images are listed or removed; a build's journal row maps its request to its key. Each held image is looked
into for `/bin/sh` (kept in the journal, never a label); one without gets the gate from a `roomgate-<digest>` volume.

A checked entry's shipped lock (`config/plugins/locks/<id>.lock`) is built as reviewed, with no lock room; one
resolved for another Python is refused (`lock_stale`).

An image is removed only by the broker that made it (`SqliteJournal.made`), since engines are shared; stale
`made` rows are forgotten at the next list, pull or remove, and the console checks no plugin still runs it.
Builds use the engine's network, held to the registry by the lock's hashes; one build at a time.
"""

from __future__ import annotations

import contextlib
import io
import posixpath
import tarfile
import threading
from collections.abc import Callable, Iterable, Mapping
from typing import TYPE_CHECKING
from dataclasses import dataclass, field

from core.rooms.app.broker import Broker
from core.rooms.domain import npmlock, roomgate
from core.rooms.domain.progress import Progress
from core.rooms.domain.image import BASE_LABEL, IMAGE_REPO, KIND_LABEL, LOCK_LABEL, Bases, ImageRequest, parse, reference
from core.rooms.domain.lock import MAX_LOCK_BYTES, Lock, check
from core.workload.spec import Refused, RoomSpec
from core.rooms.domain.tree import tree_sha256
from core.rooms.ports import Built, EngineError, ImageEngine

if TYPE_CHECKING:
    from core.rooms.adapters.journal import SqliteJournal

__all__ = ["CLOSURE_DIR", "Images", "KEPT_PROGRESS", "LOCK_SCRIPT", "LOCK_TIMEOUT_S", "Made", "NPM_LOCK_SCRIPT", "NoSuchImageError"]

#: How many requests' progress the broker keeps at once, the newest; each is bounded (`domain/progress.py`), so this bounds the whole.
KEPT_PROGRESS = 16
#: Where a template puts the closure, and so where its tree hash is taken.
CLOSURE_DIR = "/mcp"
LOCK_TIMEOUT_S = 300.0
#: The copy of one binary into the gate volume, and the most of its log that is read.
FILL_TIMEOUT_S = 60.0
FILL_LOG_BYTES = 4096
#: The lock room's script; pins arrive as validated arguments (`"$@"`), never shell text.
LOCK_SCRIPT = ('printf "%s\\n" "$@" | uv pip compile - --no-config --universal --generate-hashes --python-version "$OA_PYTHON" '
               "--no-build --no-annotate --no-header")
#: The npm lock room's script: pins as arguments, chatter to stderr, `--ignore-scripts` and `--package-lock-only`.
#: The lock prints on one line so the 1 MiB log cap cannot cut its head off.
NPM_LOCK_SCRIPT = ("mkdir /tmp/w && cd /tmp/w && npm install --package-lock-only --ignore-scripts --save-exact --no-audit --no-fund "
                   """--no-update-notifier -- "$@" >&2 && node -p 'JSON.stringify(require("./package-lock.json"))'""")


class NoSuchImageError(LookupError):
    """The broker holds no image under this key."""


@dataclass(frozen=True)
class Made:
    kind: str
    image: str
    id: str
    arch: str
    #: oci: the digest it was pulled by. pypi and npm: the closure's tree hash and the sha256 of the lock it was built from.
    digest: str = ""
    tree: str = ""
    lock: str = ""
    #: npm: the packages with an install script of their own, which the build did not run.
    scripts_skipped: tuple[str, ...] = ()
    #: npm: the requested package's `bin` by command name, from the lock: the programs the closure holds for a room to run.
    bins: Mapping[str, str] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return self.image.removeprefix(f"{IMAGE_REPO}:")


def _context(files: Mapping[str, bytes]) -> bytes:
    """The build context as a tar with nothing of the clock or the host in it, so one lock is one context."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for name, data in files.items():
            member = tarfile.TarInfo(name)
            member.size, member.mode = len(data), 0o644
            tar.addfile(member, io.BytesIO(data))
    return out.getvalue()


def _last_line(raw: bytes) -> str:
    lines = raw.decode("utf-8", "replace").strip().splitlines()
    return lines[-1][:200] if lines else "no output"


@dataclass(frozen=True)
class _Recipe:
    """What differs between lock-built kinds: images and hosts, the lock room's script and environment, the lock grammar."""

    base: str
    lock_image: str
    hosts: tuple[str, ...]
    script: str
    env: Mapping[str, str]
    check: Callable[[str, Iterable[str], Iterable[str]], Lock]


class Images:
    def __init__(self, broker: Broker, store: ImageEngine, bases: Bases, templates: Mapping[str, bytes], journal: SqliteJournal,
                 sources: Callable[[str], Mapping[str, bytes]] | None = None, locks: Callable[[str], str | None] | None = None) -> None:
        self._broker, self._store, self._bases, self._templates, self._journal = broker, store, bases, templates, journal
        self._sources, self._locks = sources, locks
        self._building = threading.Lock()
        self._progress: dict[str, Progress] = {}
        self._progress_lock = threading.Lock()

    def create(self, raw: object) -> Made:
        """`ImageError` for a malformed request, `Refused`, `EngineError`; streamed progress is kept under the request id,
        failures included."""
        request = parse(raw)
        seen = self._begin(request.id)
        try:
            if request.kind == "oci":
                made = self._pull(request, seen)
            else:
                seen.line("Waiting for any other build to finish")
                with self._building:
                    made = self._build(request, seen)
                    self._journal.built(request.id, made.tree)
            self._look_in(made)
        except BaseException:
            seen.failed = True
            raise
        seen.done = True
        return made

    def _begin(self, request_id: str) -> Progress:
        with self._progress_lock:
            self._progress.pop(request_id, None)
            while len(self._progress) >= KEPT_PROGRESS:
                self._progress.pop(next(iter(self._progress)))
            made = self._progress[request_id] = Progress()
            return made

    def progress(self, request_id: str) -> dict | None:
        """`Progress.read` for the request with this id (`ImageRequest.id`), or None for one this broker has not seen since it started."""
        with self._progress_lock:
            found = self._progress.get(request_id)
        return found.read() if found is not None else None

    def held(self) -> list[Built]:
        """What the engine holds under the broker's tag; made keys the engine lost are forgotten."""
        found = self._store.images()
        self._forget_gone({built.key for built in found})
        return found

    def _forget_gone(self, keys: set[str]) -> None:
        if gone := self._journal.made_keys() - keys:
            self._journal.unmade(gone)

    def remove(self, key: str) -> bool:
        """True when removed; False when held but made by another install (only our rows go); `NoSuchImageError` when absent."""
        self._forget_gone(self._held_keys())
        if not self._journal.made_here(key):
            if key not in self._held_keys():
                raise NoSuchImageError(key)
            self._journal.unbuilt(key)
            return False
        if not self._store.remove_image(reference(key)):
            self._journal.unbuilt(key)
            raise NoSuchImageError(key)
        self._journal.unbuilt(key)
        return True

    def _held_keys(self) -> set[str]:
        return {held.key for held in self._store.images()}

    def _look_in(self, made: Made) -> None:
        """Record whether the image has `/bin/sh`; without it, fill the gate volume before the create answers (a failed fill
        fails the create)."""
        shell = self._store.has_shell(made.id)
        self._journal.imaged(made.key, shell=shell)
        if not shell:
            with self._building:
                self._fill_the_gate()

    def _fill_the_gate(self) -> None:
        """The broker's one-shot copying the pinned busybox into `roomgate`."""
        image = self._bases.gate.image
        self._store.pull(image)
        ran = self._broker.run_once(roomgate.fill(image), FILL_TIMEOUT_S, FILL_LOG_BYTES)
        if ran.exit_code != 0:
            raise EngineError(f"the room that fills the gate volume exited {ran.exit_code}: {_last_line(ran.stderr)}")

    def _pull(self, request: ImageRequest, seen: Progress | None = None) -> Made:
        key = request.digest.removeprefix("sha256:")
        held = self._held_keys()
        self._forget_gone(held)
        new = key not in held
        built = self._store.pull(f"{request.ref}@{request.digest}", progress=seen.feed if seen is not None else None)
        self._store.tag(built.id, key)
        if new:
            self._journal.made(key)
        return Made("oci", reference(key), built.id, built.arch, digest=request.digest)

    def _build(self, request: ImageRequest, seen: Progress | None = None) -> Made:
        recipe = self._recipe(request.kind)
        source = self._source(request)
        if seen is not None:
            seen.line("Resolving the package's dependencies")
        lock = recipe.check(self._lock(request, recipe), request.pins, recipe.hosts)
        if seen is not None:
            seen.line("Building the image")
        context = _context({"Dockerfile": self._templates[request.kind], **lock.files, **{f"src/{path}": data for path, data in source.items()}})
        built = self._store.build(context, {"BASE": recipe.base},
                                  {KIND_LABEL: request.kind, BASE_LABEL: recipe.base, LOCK_LABEL: lock.sha256},
                                  progress=seen.feed if seen is not None else None)
        try:
            tree = self._tree(built.id)
            held = next((image for image in self._store.images() if image.key == tree), None)
            if held is None:
                self._store.tag(built.id, tree)
                self._journal.made(tree)
            elif held.base == recipe.base:       # the same closure on the same base: the older image keeps the tag
                if held.id != built.id:
                    self._store.remove_image(built.id)
                return Made(request.kind, reference(tree), held.id, held.arch, tree=tree, lock=held.lock,
                            scripts_skipped=lock.scripts_skipped, bins=lock.bins)
            else:                                # the base moved: this image takes the tag and the older one goes
                self._store.tag(built.id, tree)
                self._journal.made(tree)
                with contextlib.suppress(EngineError):
                    self._store.remove_image(held.id)
        except Exception:
            with contextlib.suppress(EngineError):
                self._store.remove_image(built.id)
            raise
        return Made(request.kind, reference(tree), built.id, built.arch, tree=tree, lock=lock.sha256, scripts_skipped=lock.scripts_skipped,
                    bins=lock.bins)

    def _source(self, request: ImageRequest) -> Mapping[str, bytes]:
        """The files a bundled image's closure is given beside its lock; none for any other kind."""
        if request.kind != "bundled":
            return {}
        if self._sources is None:
            raise Refused("no_such_source", "this broker ships no first-party connector source")
        return self._sources(request.ref)

    def _recipe(self, kind: str) -> _Recipe:
        if kind == "npm":
            npm = self._bases.npm
            return _Recipe(npm.build, npm.lock, npm.hosts, NPM_LOCK_SCRIPT,
                           {"HOME": "/tmp", "npm_config_cache": "/tmp/npm-cache"}, npmlock.check)
        pypi = self._bases.pypi
        return _Recipe(pypi.build, pypi.lock, pypi.hosts, LOCK_SCRIPT,
                       {"HOME": "/tmp", "UV_CACHE_DIR": "/tmp/uv-cache", "UV_PYTHON_DOWNLOADS": "never",  # noqa: S108
                        "OA_PYTHON": pypi.python}, check)

    def _tree(self, image: str) -> str:
        try:
            with contextlib.closing(self._store.closure(image, CLOSURE_DIR)) as chunks:
                return tree_sha256(chunks, root=posixpath.basename(CLOSURE_DIR))
        except tarfile.TarError as exc:
            raise EngineError("the engine's export of the closure is not a tar") from exc

    @staticmethod
    def _made_for_this_base(text: str, recipe: _Recipe) -> str:
        """A shipped pypi lock's `# python <x.y>` must match the base; a mismatch is refused, never re-resolved."""
        python = recipe.env.get("OA_PYTHON")
        header = text.split("\n", 1)[0]
        if python is not None and header != f"# python {python}":
            made = header.removeprefix("# python ") if header.startswith("# python ") else "no Python version"
            raise Refused("lock_stale", f"the lock shipped for this connector was made for {made}, and its room now builds on Python {python}, so it is not used; "
                                        "a new lock has to be reviewed and shipped")
        return text

    def _lock(self, request: ImageRequest, recipe: _Recipe) -> str:
        """The shipped lock for this request, else the lock room's output, checked either way against the pins.

        The lock room is the broker's one-shot: audited, hardened, registry hosts only, removed."""
        if self._locks is not None and (shipped := self._locks(request.id)) is not None:
            return self._made_for_this_base(shipped, recipe)
        self._store.pull(recipe.lock_image)
        spec = RoomSpec(image=recipe.lock_image, command=("sh", "-c", recipe.script, "lock", *request.pins), hosts=recipe.hosts,
                        env=dict(recipe.env))
        ran = self._broker.run_once(spec, LOCK_TIMEOUT_S, MAX_LOCK_BYTES + 1)
        if ran.exit_code != 0:
            raise EngineError(f"the lock room exited {ran.exit_code}: {_last_line(ran.stderr)}")
        return ran.stdout.decode("utf-8", "replace")
