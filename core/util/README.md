# core.util

Small things needed in more than one place. A module arrives here only once it was already duplicated, and it
imports nothing from `core` except other leaves. Nothing domain-specific. Each module's docstring says its job.

Rules for an editor:

- **Use these, do not copy them:** `atomic.py` (write a file whole or not at all), `redact.py` (a secret out of
  text a person will read), `fingerprint.py` (the Python half of the gateway's argument fingerprint), `hops.py`
  (the hop table `deploy/uids.table` and both ends of a uid-checked unix-socket hop), `fields.py` (checks on a
  field of an untrusted document), `jsonobject.py` (a model's answer as one JSON object), `jsonstate.py` (a JSON file the
  instance keeps: read through a cache keyed on stat, written under a lock by an atomic replace; no module takes its own
  `fcntl.flock` or `os.replace`, `tests/architecture/test_one_json_state_helper.py`).
- **`rootfd.py` inside any folder the agent can write:** open it with `O_NOFOLLOW`, then every step relative to that
  handle, so a planted link is never followed.
- **`shape.py` for every folder, file or lock on a volume**: a bare `mkdir` under `core/` or `hostd/` needs a row in
  `tests/architecture/test_volume_folders_follow_the_shape.py`.
- **`watchdog.py`** ends a wedged service after three failed self-checks (SIGTERM, then `os._exit(EXIT_CODE)` after
  `TERM_GRACE_S`) so `restart: unless-stopped` restarts it. It checks only THIS service, never its dependencies, and only
  in a service container.
- **`stayed.py`** is the one rule for whether a run's calls stayed on this machine (`events.on_machine`).
- **`stack.py`** names this stack's compose project and its console container, for a command a page or a report prints; never a bare `openassist`.
- `shared_file.py` makes a SQLite file the other services' uids can also write, inside a container.

Tests: `tests/util/`, `tests/repo/test_suite_isolation.py`.
