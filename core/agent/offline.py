"""A shell command that can only work with a network, caught before anyone is asked about it.

The runner has no network, so `git clone <url>`, `pip install <name>`, `curl <url> | sh` and the like can
only fail, after a pointless card. `needs_network` names such a line and the gate refuses it before a card,
pointing at `fetch_source` and the offline install. It only refuses more: unreadable or offline-capable
lines go to the gateway. Each sentence asks the model to tell the person what was refused and why.
"""

from __future__ import annotations

import re
import shlex

__all__ = ["needs_network"]

_SEPARATORS = {"&&", "||", ";", "|", "&", "\n"}
#: A redirection operator as `shlex` cuts it (`>`, `>>`, `>&`, `&>`, `<`, `<<`, `<&`): it and the word after it are no command's arguments.
_REDIRECT = re.compile(r"&?(?:>>?|<<?)&?")
_URL = re.compile(r"^(?:[a-z][a-z0-9+.-]*://|git@[^:]+:)", re.IGNORECASE)
_GITHUB = re.compile(r"github\.com[/:]([A-Za-z0-9-]+)/([A-Za-z0-9._-]+?)(?:\.git)?/?$", re.IGNORECASE)
_PIP_VALUED = {"-f", "--find-links", "-t", "--target", "--prefix", "--root", "-c", "--constraint", "-i", "--index-url",
               "--extra-index-url", "--cache-dir", "--python", "-p", "--src", "--platform", "--python-version", "--only-binary", "-r",
               "--requirement", "-e", "--editable"}

_NAME_END = re.compile(r"[\[<>=!~;@ ]")

_RAW_GITHUB = re.compile(r"^https?://raw\.githubusercontent\.com/([A-Za-z0-9-]+)/([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+)/", re.IGNORECASE)
_GITHUB_PAGE = re.compile(r"^https?://(?:www\.)?github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9._-]+?)(?:\.git)?(?:/|$)", re.IGNORECASE)
_DOWNLOADERS = {"curl", "wget"}
_SHELLS = {"sh", "bash", "zsh", "dash"}

_TELL = ("Tell the person in one plain line what was refused and why (this shell has no network, so you will use fetch_source) "
         "before you go on.")

#: The offline pip steps, also under fetch_source's own result. `.venv` because uv finds it by itself; the shell is sh, where `source` does not exist.
MAKE_VENV = "uv venv --allow-existing"
VENV = MAKE_VENV + " (it makes .venv, which uv finds by itself: this shell is sh, so no `source`)"
PIP_OFFLINE = VENV + ", then uv pip install --offline --no-index --find-links sources --only-binary :all: {name}"

_INSTALL = (f"Install from the files offline: {PIP_OFFLINE.format(name='<name>')}; "
            "for npm, npm install --offline --ignore-scripts sources/<file>.tgz.")


def _segments(command: str) -> list[list[str]] | None:
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        words = list(lexer)
    except ValueError:
        return None
    out, current = [], []
    target = False
    for word in words:
        if target:
            target = False
        elif _REDIRECT.fullmatch(word):
            # A REDIRECT IS NO OPERAND: `2>&1` lexes as `2`, `>&`, `1`, and `2` read as a package refused `pip install -e . 2>&1` as `pip install 2`.
            if current and current[-1].isdigit():
                current.pop()
            target = True
        elif word in _SEPARATORS:
            out.append(current)
            current = []
        else:
            current.append(word)
    out.append(current)
    return [segment for segment in out if segment]


def _program(words: list[str]) -> tuple[str, list[str]]:
    """The command word (its basename) and its arguments, past leading assignments and `sudo`."""
    while words and ("=" in words[0] and not words[0].startswith("-") or words[0] in ("sudo", "env", "command", "exec")):
        words = words[1:]
    if not words:
        return "", []
    return words[0].rsplit("/", 1)[-1].lower(), words[1:]


def _operands(args: list[str], valued: set[str]) -> list[str]:
    out, skip = [], False
    for arg in args:
        if skip:
            skip = False
        elif arg in valued:
            skip = True
        elif not arg.startswith("-"):
            out.append(arg)
    return out


def _local(operand: str) -> bool:
    return operand.startswith((".", "/", "~")) or "/" in operand or operand.endswith((".whl", ".tgz", ".tar.gz", ".zip"))


def _sentence(what: str, source: str) -> str:
    ask = f"call fetch_source {source}" if source else "call fetch_source (github:owner/repo, pypi:name or npm:name)"
    return (f"This shell has no network, so {what} cannot download anything; nothing was run and nobody was asked. To get it, {ask}, "
            f"which saves it in sources/. {_INSTALL} {_TELL}")


def _download(name: str, args: list[str], piped: bool) -> str | None:
    """`curl <url>` or `wget <url>` (install scripts included): the GitHub source when the URL names a repo, else the three it can."""
    urls = [a for a in args if re.match(r"^https?://", a, re.IGNORECASE)]
    if not urls:
        return None
    url = urls[0]
    what = f"`{name} {url}`" + (" piped to a shell" if piped else "")
    if found := _RAW_GITHUB.match(url):
        owner, repo, ref = found.groups()
        path = url[found.end():]
        return (f"This shell has no network, so {what} cannot download anything; nothing was run and nobody was asked. "
                f"Call fetch_source github:{owner}/{repo}@{ref}, which unpacks the repo into a folder it names; {path or 'the file'} is in that "
                f"folder to read{', and to run once you have read it and it needs no network' if piped else ''}. {_INSTALL} {_TELL}")
    if found := _GITHUB_PAGE.match(url):
        return _sentence(what, f"github:{found.group(1)}/{found.group(2)}")
    return (f"This shell has no network, so {what} cannot download anything; nothing was run and nobody was asked. fetch_source reaches "
            f"GitHub, PyPI and npm (github:owner/repo, pypi:name, npm:name), which save into sources/; a page can be read with web_fetch. {_TELL}")


def _pip(args: list[str], spelled: str) -> str | None:
    if not args or args[0] not in ("install", "download") or "--no-index" in args or "--offline" in args:
        return None
    names = [a for a in _operands(args[1:], _PIP_VALUED) if not _local(a)]
    if not names:
        return None
    name = _NAME_END.split(names[0], maxsplit=1)[0]
    return _sentence(f"`{spelled} {args[0]} {names[0]}`", f"pypi:{name}" if name else "")


def needs_network(command: str) -> str | None:
    """Why the line cannot work without a network, naming fetch_source, or None when it might work offline or cannot be read."""
    segments = _segments(command or "") or []
    piped = any(_program(segment)[0] in _SHELLS for segment in segments[1:])
    for segment in segments:
        name, args = _program(segment)
        if name in _DOWNLOADERS:
            if (said := _download(name, args, piped)) is not None:
                return said
        elif name == "git" and args[:1] == ["clone"]:
            urls = [a for a in args[1:] if _URL.match(a) or a.startswith("https:") or a.startswith("http:")]
            if urls:
                found = _GITHUB.search(urls[0])
                return _sentence("`git clone`", f"github:{found.group(1)}/{found.group(2)}" if found else "")
        elif name in ("pip", "pip3"):
            if (said := _pip(args, name)) is not None:
                return said
        elif name.startswith("python") and args[:2] == ["-m", "pip"]:
            if (said := _pip(args[2:], "pip")) is not None:
                return said
        elif name == "uv" and args[:2] == ["pip", "install"]:
            if "--offline" not in args and "--no-index" not in args:
                names = [a for a in _operands(args[2:], _PIP_VALUED) if not _local(a)]
                if names:
                    return _sentence(f"`uv pip install {names[0]}`", f"pypi:{_NAME_END.split(names[0], maxsplit=1)[0]}")
        elif name in ("npm", "pnpm", "yarn") and args[:1] and args[0] in ("install", "i", "add", "ci"):
            if "--offline" in args:
                continue
            names = [a for a in _operands(args[1:], {"--prefix", "-C"}) if not _local(a)]
            if names or len(_operands(args[1:], {"--prefix", "-C"})) == 0:
                return _sentence(f"`{name} {args[0]}{' ' + names[0] if names else ''}`", f"npm:{names[0]}" if names else "")
        elif name in ("apt", "apt-get", "apk", "brew", "dnf", "yum") and args[:1] and args[0] in ("install", "add"):
            return (f"This shell has no network and no root, so `{name} {args[0]}` cannot install anything; nothing was run and nobody was "
                    "asked. It already has git, python with uv, node with npm, jq and unzip; for a repo or a package, call "
                    f"fetch_source, which saves it in sources/. {_INSTALL} {_TELL}")
    return None
