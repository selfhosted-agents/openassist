# hello-space

A space, and no server: `plugin.json` and `io.openassist/space.json`. A space is data and runs no code. It arranges a page of its own
(blocks from the closed kit), an area of memory, quick asks, and reads of tools of connectors the owner already installed, which run only while
that tool is a read at Allow.

`space.json`'s `name` is the package's name, and `memory.area` must be an area that does not exist yet: the install refuses one an installed
space, a listed space or a seal of the owner's already holds, and the card names the new area. A package's space may not read folders
(`files`, the `files-*` feeds) or name a template; only the checked list and the product's own templates do. A package carries a server or
a space, never both, and a space carries no skills. The fields are described in `contracts/space.schema.json`.

```
openassist plugins validate examples/hello-space
openassist plugins pack examples/hello-space
```

`validate`'s summary of the card the owner sees (the card itself says nobody reviewed it, and lists every widget, read and quick ask):

```
hello-space 0.1.0: A first space: a page of its own with notes and one quick ask, and no server.
  A space, and no server: no host, secret, folder or code of its own. Its card says nobody reviewed it.
  It can keep its notes in a new area of memory of its own, hello
  It can show 1 widget on a page of its own
  It can offer 1 quick ask
```
