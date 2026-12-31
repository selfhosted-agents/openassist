"""`openassist plugins seed NAME [--folder DIR [--mode ro|rw]] [--yes]`: install a checked plugin from the terminal, and give it a folder.
`openassist plugins install <source>` is the same for any source the console installs from (`_install_any`); the author's verbs, `validate`,
`pack` and `pin`, are `plugins_author.py`'s and need no console.

The seed is a client of the console and holds no writer of the store: every write it causes is a call the owner's bearer opens. It asks the
console to install the checked entry (`POST /plugins/install`), waits for the card, prints the card whole and asks y/N (`--yes` answers for
the owner, and the card is printed first all the same), and decides it at the one door that accepts (`POST /approvals/{id}/decide`) with the
fingerprint of the card it read, so a card that changed since is not the card answered. The plugin store is written by accept; the folder
by `PUT /plugins/{name}/settings` (or `POST /plugins/{name}/folders` for a plugin's folder slot), which run `postures.set_files`' rules on the
instance that installed the plugin.

**THE CARD IS TEXT, NEVER A COMMAND FOR THE TERMINAL.** The card is read back from the approvals row, which the agent's container can write
(accept compares it with the console's own record of the install, so a rewritten card installs nothing, but it would already be on the
screen). No route offers the card the console rebuilt from that record, so the seed refuses, and denies, a card holding any string a terminal
could act on (`str.isprintable` is false: C0 and C1 controls, escapes, bidi and other format characters) before it prints a byte of it, and
writes out every such character, the newline included, in everything else it prints (`_visible`).

**ONLY THE CONSOLE'S CONTAINER HOLDS THE BEARER.** It is `OPENASSIST_API_TOKEN` (`deploy/mint-secrets.sh`): the agent holds the cell token and
the runner nothing, and neither opens a route the seed calls.

Exit codes: 0 done, 1 refused or failed (the sentence is on stderr), 2 the owner said no and nothing was installed.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any

from core import profile as profile_mod
from core.api.v1 import TokenUnavailable, api_token
from core.cli import plugins_author as author
from core.plugins.domain import installcard
from core.plugins.domain.block import check_name

__all__ = ["_cmd_plugins", "ACTIONS", "POLL_S"]

OK, REFUSED, DECLINED = 0, 1, 2
USAGE = "usage: openassist plugins seed NAME [--folder DIR [--mode ro|rw]] [--yes]"
INSTALL_USAGE = ("usage: openassist plugins install checked:<name>|registry:<name>|package:<https url>#sha256=<hex> "
                 "[--folder DIR [--mode ro|rw]]")
#: How often the install is looked at, and how long the seed waits for its card before it leaves the install running: the same command
#: again finds that install and follows it.
POLL_S = 1.0
WAIT_S = 1800.0
CALL_S = 300


class _Refused(Exception):  # noqa: N818
    """A sentence for the owner; the verb exits 1 with it."""


def _visible(text: str, *, lines: bool = False) -> str:
    """`text` with every character a terminal would act on written out as what it is (`\\x1b`, `\\x9b`, `\\u202e`, `\\x0a`). The newline stays
    only where the lines are the seed's own (`lines`: the card); in a sentence from the console it would start a line the seed never wrote."""
    return "".join(char if (lines and char == "\n") or char.isprintable() else f"\\x{ord(char):02x}" if ord(char) < 0x100
                   else f"\\u{ord(char):04x}" if ord(char) < 0x10000 else f"\\U{ord(char):08x}" for char in text)


def _unsafe(value: Any) -> bool:
    """Whether any string in `value`, keys included, is one a terminal would act on. A card the console builds holds none: every field of it
    is a grammar or the first line of a description with the unprintable already filtered out."""
    if isinstance(value, str):
        return not value.isprintable()
    if isinstance(value, dict):
        return any(_unsafe(key) or _unsafe(item) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return any(_unsafe(item) for item in value)
    return False


def _say(text: str = "") -> None:
    print(f"  {_visible(text)}" if text else "")


def _note(text: str) -> None:
    print(f"  {_visible(text)}", file=sys.stderr)


def _refuse(text: str) -> int:
    print(f"  refused  {_visible(text)}", file=sys.stderr)
    return REFUSED


def _said(exc: urllib.error.HTTPError) -> str:
    """The sentence a refusing route sent, else only its status."""
    try:
        body = json.loads(exc.read().decode(errors="replace"))
    except ValueError:
        body = None
    said = body.get("detail", body) if isinstance(body, dict) else None
    if isinstance(said, dict):
        said = said.get("detail") or said.get("error")
    return f"the console refused (HTTP {exc.code}): {said}" if isinstance(said, str) and said else f"the console refused (HTTP {exc.code})"


def _call(method: str, path: str, bearer: str, body: dict[str, Any] | None = None) -> Any:
    url = f"http://127.0.0.1:{int(profile_mod.active().port)}/api/v1{path}"
    headers = {"Authorization": f"Bearer {bearer}", **({"Content-Type": "application/json"} if body is not None else {})}
    request = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=CALL_S) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        raise _Refused(_said(exc)) from None
    except OSError as exc:
        raise _Refused(f"cannot reach this instance's API at {url} ({exc}); start it with `openassist serve` and run this again") from None
    except ValueError:
        raise _Refused("the console's answer was not JSON") from None


def _deny(card_id: int, bearer: str) -> None:
    """Close the card this verb filed, so that no other tap can answer it."""
    try:
        _call("POST", f"/approvals/{card_id}/decide", bearer, {"decision": "deny"})
    except _Refused as exc:
        _note(f"the card stays waiting ({exc}); close it with `openassist approve {card_id} --deny`")


def _yes(prompt: str) -> bool:
    try:
        return input(prompt).strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def _the_path(name: str, files: list[dict[str, Any]]) -> str:
    """The path of the plugin's room the folder is for: the seed gives one folder, to a plugin that declares exactly one. The folders already
    added to a slot are rows of a plugin's page beside its entry (they name their `slot`), not paths it declared."""
    files = [f for f in files if "slot" not in f]
    if not files:
        raise _Refused(f"{name} takes no folder: it declares no path in its room.")
    if len(files) > 1:
        raise _Refused(f"{name} takes {len(files)} folders ({', '.join(str(f['path']) for f in files)}); the seed gives one, "
                       f"so pick them on the connector's page.")
    return str(files[0]["path"])


def _card(name: str, bearer: str, source: str = "") -> tuple[int, dict[str, Any], str]:
    """Start the install of `source` (`checked:<name>` when empty), wait for its card, and read it: (the approval's id, the card, the
    fingerprint the tap must carry). The card must be of `name`; an empty `name` takes the name the card gives, once it is a plugin's name."""
    job = _call("POST", "/plugins/install", bearer, {"source": source or f"checked:{name}"})["job"]
    shown = name or source
    deadline, step = time.monotonic() + WAIT_S, ""
    while True:
        got = _call("GET", f"/plugins/install/{job}", bearer)
        if got["state"] == "failed":
            raise _Refused(got.get("error") or f"installing {shown} failed")
        if got["state"] == "needs_accept" and got.get("card_id") is not None:
            break
        if got["state"] != "installing":
            raise _Refused(f"the install of {shown} is {got['state']}, so no card is waiting for you")
        if got["step"] != step:
            step = got["step"]
            _note(f"{step} ...")
        if time.monotonic() > deadline:
            raise _Refused(f"the install of {shown} is still running; run this again to follow it")
        time.sleep(POLL_S)
    card_id = int(got["card_id"])
    detail = _call("GET", f"/approvals/{card_id}", bearer)
    plugin, sha = (detail.get("preview") or {}).get("plugin"), detail.get("content_sha256")
    if not (detail.get("pending") and detail.get("preview_verified") is True and sha and isinstance(plugin, dict) and _named(plugin, name)
            and plugin.get("source") == (source or f"checked:{name}")):
        _deny(card_id, bearer)
        raise _Refused(f"the card for {shown} cannot be read whole, so it was denied and nothing was installed")
    if _unsafe(plugin):
        _deny(card_id, bearer)
        raise _Refused(f"the card for {shown} holds a character a terminal would act on, so it was not printed, it was denied and nothing "
                       f"was installed")
    return card_id, plugin, str(sha)


def _named(plugin: dict[str, Any], name: str) -> bool:
    """Whether the card is of `name`, or (no name asked for) of a name a plugin may have."""
    if name:
        return plugin.get("name") == name
    try:
        check_name(plugin.get("name"))
    except ValueError:
        return False
    return True


def _give_folder(name: str, path: str, folder: str, mode: str | None, bearer: str, *, fresh: bool) -> None:
    """The folder is `PUT /plugins/{name}/settings`'s to write, on the console that installed the plugin: its grammar, the plugin's ceiling and
    the tier's rule are its sentences. A path that is a folder slot takes it with `POST /plugins/{name}/folders` instead, which is one folder
    added to the ones the slot holds, by the same rules."""
    held = _call("GET", f"/plugins/{name}", bearer).get("files", ())
    slot = any(f.get("path") == path and f.get("many") for f in held)
    row = {"path": path, "host_dir": folder, **({"mode": mode} if mode else {})}
    try:
        saved = (_call("POST", f"/plugins/{name}/folders", bearer, {"host_dir": folder, **({"mode": mode} if mode else {})}) if slot
                 else _call("PUT", f"/plugins/{name}/settings", bearer, {"files": [row]}))
    except _Refused as exc:
        raise _Refused(f"{exc} " + (f"{name} is installed without a folder; run this again with another --folder." if fresh
                                    else "Nothing was changed.")) from None
    for given in saved.get("files", ()):
        if given.get("host_dir") == folder and (given.get("slot") == path if slot else given.get("path") == path):
            _say(f"{given.get('path')} is {given.get('host_dir')} ({'read-only' if given.get('mode') == 'ro' else 'read and write'}).")
    _say("The room mounts it at the connector's next start; the broker refuses a folder it must not mount, and says so then.")


def _install(name: str, args: argparse.Namespace, bearer: str, source: str = "") -> tuple[str, str] | None:
    """The card put to the owner and, on a yes, accepted. The plugin's name and the path of the folder it takes (empty without `--folder`), or
    `None` when the owner said no. `source` is any source the console installs from (`checked:<name>` when empty); the card names the plugin."""
    card_id, plugin, sha = _card(name, bearer, source)
    name = str(plugin["name"])
    try:
        path = _the_path(name, plugin["files"]) if args.folder else ""
    except _Refused:
        _deny(card_id, bearer)
        raise
    print(_visible(installcard.text(plugin), lines=True))
    if args.folder:
        _say(f"Folder: {args.folder}, shown to it as {path}{f' ({args.mode})' if args.mode else ''}.")
    if args.yes:
        _say("--yes: approving the card above.")
    elif not _yes("  Install it? [y/N] "):
        _deny(card_id, bearer)
        _say("You said no, so nothing was installed.")
        return None
    try:
        done = _call("POST", f"/approvals/{card_id}/decide", bearer, {"decision": "approve", "content_sha256": sha})
    except _Refused:
        _deny(card_id, bearer)     # a 409 (the card changed) decides nothing, so the card the seed filed is still waiting
        raise
    if done.get("status") != "installed":
        raise _Refused(str(done.get("output") or f"approving the card did not install {name}"))
    _say(f"{name} is installed. {done.get('output') or ''}".strip())      # the console's line no longer names the plugin: the card's page does, and this has no page
    for flow in done.get("connect") or ():
        if flow.get("url"):
            _say(f"Connect {flow.get('name')}: {flow['url']}")
    return name, path


def _run(name: str, args: argparse.Namespace, bearer: str) -> int:
    listed = _call("GET", "/plugins/checked", bearer)
    row = next((r for r in listed if r["name"] == name), None)
    if row is None:
        raise _Refused(f"{name} is not on the checked list ({', '.join(r['name'] for r in listed) or 'it is empty'}).")
    fresh = not row["installed"]
    if fresh:
        done = _install(name, args, bearer)
        if done is None:
            return DECLINED
        path = done[1]
    else:
        _say(f"{name} is already installed, so there is no card to put to you.")
        path = _the_path(name, _call("GET", f"/plugins/{name}", bearer)["files"]) if args.folder else ""
    if args.folder:
        _give_folder(name, path, args.folder, args.mode, bearer, fresh=fresh)
    elif not fresh:
        _say("Give it a folder with --folder DIR.")
    return OK


def _seed(args: argparse.Namespace) -> int:
    name = args.target or ""
    try:
        check_name(name)
    except ValueError:
        return _refuse(USAGE)
    if args.mode and not args.folder:
        return _refuse(f"--mode is the folder's mode, so it needs --folder. {USAGE}")
    try:
        bearer = api_token()
    except TokenUnavailable as exc:
        return _refuse(str(exc))
    try:
        return _run(name, args, bearer)
    except _Refused as exc:
        return _refuse(str(exc))
    except KeyboardInterrupt:
        return _refuse("interrupted. An install the console had started keeps running; run this again to follow it.")


def _install_any(args: argparse.Namespace) -> int:
    """`openassist plugins install <source>`: `seed` for any source the console installs from. A `checked:<name>` is `seed` itself; any other
    source (`registry:<name>`, `package:<url>#sha256=<hex>`) goes the same way, through the console's install, its card printed whole, and the
    owner's typed y, then the same one door that accepts. NOBODY REVIEWED SUCH A SOURCE, SO NOTHING ANSWERS ITS CARD BUT THE OWNER: `--yes` is
    refused, and so is a stdin that is not a terminal. Nothing here installs a byte: the console fetches, checks and builds the card."""
    source = (args.target or "").strip()
    if source.startswith("checked:"):
        args.target = source.removeprefix("checked:")
        return _seed(args)
    if not source.startswith(("registry:", "package:")):
        return _refuse(INSTALL_USAGE)
    if args.yes:
        return _refuse("--yes answers only a checked connector's card. A package or a registry server nobody reviewed is answered by you: read its "
                       "card and type y.")
    if not sys.stdin.isatty():
        return _refuse("this needs you at a terminal to read the card and type y; without one, add the source on the console's Connectors page "
                       "and approve its card on the Approvals page.")
    if args.mode and not args.folder:
        return _refuse(f"--mode is the folder's mode, so it needs --folder. {INSTALL_USAGE}")
    try:
        bearer = api_token()
        done = _install("", args, bearer, source)
        if done is None:
            return DECLINED
        if args.folder:
            _give_folder(*done, args.folder, args.mode, bearer, fresh=True)
        return OK
    except TokenUnavailable as exc:
        return _refuse(str(exc))
    except _Refused as exc:
        return _refuse(str(exc))
    except KeyboardInterrupt:
        return _refuse("interrupted. An install the console had started keeps running; run this again to follow it.")


ACTIONS = {"seed": _seed, "install": _install_any, **author.ACTIONS}
#: The verbs `--help` lists: `lint` is `validate` under the name it had first, and is left out.
VERBS = ("validate", "pack", "pin", "install", "seed")


def _cmd_plugins(args: argparse.Namespace) -> int:
    if args.action not in ACTIONS:
        return _refuse(f"no plugins verb {args.action}: use one of {', '.join(VERBS)}")
    return ACTIONS[args.action](args)
