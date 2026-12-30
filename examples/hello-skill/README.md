# hello-skill

`hello-plugin` plus one skill, `skills/greet/SKILL.md`, in [Agent Skills](https://agentskills.io/specification) form: frontmatter with
`name` (the folder's name), `description` (what it is for and when to use it) and `allowed-tools`.

A skill ships inside a package only. `allowed-tools` is narrowed to this connector's own tools when it is installed (`echo` here); a name that is
not one of them refuses the install. A `scripts/` folder is listed on the card and never installed.

```
openassist plugins validate examples/hello-skill
openassist plugins pack examples/hello-skill
```

The loop, the files and the card are `hello-plugin`'s; see its README. The card adds `Skills: greet`.
