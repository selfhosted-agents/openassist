# hello-plugin

The smallest connector package OpenAssist installs: the MCP reference server
([`@modelcontextprotocol/server-everything`](https://www.npmjs.com/package/@modelcontextprotocol/server-everything)),
with no host, no secret, no memory and no folder, and one tool held to a card. Copy this folder to start your own.

The manifest is read without running any connector code.

## Before you start: the CLI

The `openassist` command ships in the product's image, and in a checkout of this repository:

```
# from a checkout (needs uv): run it from the repository's folder
uv sync
uv run openassist plugins validate path/to/your-plugin

# on a running install: copy the folder into the console's container, then run it there
docker compose cp path/to/your-plugin console:/tmp/your-plugin
docker compose exec console openassist plugins validate /tmp/your-plugin
```

`validate`, `pack` and `pin` need no console. `install` talks to one, so it runs where the console is.

## The four files

| File | What it says | Read by |
|---|---|---|
| `plugin.json` | The name, version, description, licence and repository (an Agent Plugins 1.0 manifest; `commands`, `agents` and `hooks` are listed on the card and not loaded) | `core/plugins/domain/package.py` |
| `mcp.json` | One stdio server. `command` is one token, never a shell; `args` and `env` are passed as they are | `core/plugins/domain/launch.py` |
| `io.openassist/permissions.json` | Each server's image (an exact `npm`, `pypi` or `oci` pin), the hosts it may reach, its secrets, memory and folders, and the tools it tightens | `core/plugins/domain/block.py` |
| `.gitattributes` | What a tag's tarball leaves out (`export-ignore`): give every file that is not the package's this mark | `git archive` |

`.vscode/settings.json` binds `contracts/plugin.schema.json`, `permissions.schema.json` and `space.schema.json` to these files by
`fileMatch`, for completion and hover in the editor. The paths are relative to this folder inside the OpenAssist repository; point them at
your copy of `contracts/` when you move the folder. The parser decides; the schema describes.

Three rules hold for `permissions.json`: a block only tightens (a tool can be made `write` or `send`, or start at Ask, never looser);
anything it does not name is refused (`hosts: []` means the room has no way out); and the tier is the owner's risk profile's, not yours.

## Publish, two ways

Validate first, wherever the package will live. It runs offline and prints every problem, one line each, as
`<file>: <field>: <what is wrong> (<how to fix>)`; it exits 1 when there is one. `--json` prints the same as one JSON object for CI,
and `lint` is the same verb.

```
openassist plugins validate path/to/your-plugin
```

**Tag and pin.** Your repository is the host. A tag's tarball answers 200 at codeload.github.com and holds the tracked files that are not
`export-ignore`d, so no `pack` is needed. Its sha256 is GitHub's archive of the tag, not `pack`'s.

```
git tag v0.1.0 && git push origin v0.1.0
openassist plugins pin https://codeload.github.com/<owner>/<repo>/tar.gz/refs/tags/v0.1.0
#   -> package:https://codeload.github.com/<owner>/<repo>/tar.gz/refs/tags/v0.1.0#sha256=<64 hex>
```

**Pack and host.** `pack` writes the `.tgz` itself, and you host it at any https URL that answers 200 with those exact bytes. It takes only
the files the format defines: `plugin.json`, `mcp.json`, `io.openassist/`, `skills/` and a top-level `README` or `LICENSE`. It lists them
with their sizes before it writes, and it refuses a dotfile, a key- or secret-shaped name, `node_modules/` or a link under those paths.
The same folder gives the same sha256 on any machine with stock zlib.

```
openassist plugins pack path/to/your-plugin --out dist
# upload dist/your-plugin-0.1.0.tgz, then
openassist plugins pin https://downloads.example.org/your-plugin-0.1.0.tgz
```

Either way, `pin` downloads the URL once, as the console will, validates the bytes and prints the source line. The console follows no
redirect, so a GitHub release asset cannot be pinned, because it redirects to a signed URL. There is no install from a local folder: try
a change by pinning a pre-release tag.

**Install.** The owner runs this on the console, or pastes the source on the Connectors page:

```
docker compose exec console openassist plugins install 'package:https://...#sha256=<64 hex>'
```

The console fetches and checks the package and files its card. The CLI prints the card and waits for the owner to type y. A package or
registry server nobody reviewed is never approved by `--yes` or by a script: without a terminal, approve its card on the Approvals page.

## The card the owner will see

```
hello-plugin 0.1.0: A first plugin: the MCP reference server, with one tool held to a card.
  Server everything: npm @modelcontextprotocol/server-everything@2.2.1, started as mcp-server-everything
  Hosts it may reach: none (its room has no way out)
  Secrets: none
  Memory: none
  Files: none
  Tools the package tightens:
    echo: tightened to send; the card shows message before a call
  Every other tool starts where the owner's risk profile puts its direction, read from the server at install.
  Tier: worked out at install from the tools the server lists; a package is scored as another publisher's.
```

That is `validate`'s summary. The console's card adds every tool the server lists, with where each starts and its own description, and the
tier: a package nobody reviewed starts high. `validate` does not check offline that `echo` and its `message` argument are names the server
lists. The install room learns the tool list, and the card shows it.

Listed is not audited: the checked list vouches for the pin and the declared reach, not for the server's code.
