/* What each built-in tool does, by the gateway's own name for it (`gateway/internal/effects/table.go`, a closed list a plugin cannot take), as a card asks
 * it, and which of its arguments is its target or its content. ONE TABLE for the card's own first line (`cardTitle.ts`) and every list that names a card
 * (`askTitle.ts`: the queue, the decided list, Today), so a held `memory_edit_head` is "Change a line of your memory?" everywhere and never its tool's
 * name with a question mark. */
export type Builtin = { ask: string; /** What the call is doing while it runs, as the mark says it (`nowline.ts`): the verb a checked connector's tool takes from the checked list, for a tool that has none. */ doing: string; fields?: [label: string, arg: string][] };

/** Built-in tools by their gateway name: what each does, and which of its arguments is its target or its content. */
export const BUILTINS: Record<string, Builtin> = {
  bash: { ask: "Run a command?", doing: "Running a command" },
  Write: { ask: "Write a file?", doing: "Writing a file", fields: [["File", "file_path"], ["Content", "content"]] },
  Edit: { ask: "Change a file?", doing: "Changing a file", fields: [["File", "file_path"]] },
  NotebookEdit: { ask: "Change a notebook?", doing: "Changing a notebook", fields: [["File", "notebook_path"]] },
  write_file: { ask: "Write a file?", doing: "Writing a file", fields: [["File", "path"], ["Content", "content"]] },
  edit_note: { ask: "Change a note?", doing: "Changing a note", fields: [["File", "path"], ["Content", "body"]] },
  delete_note: { ask: "Delete a note?", doing: "Deleting a note", fields: [["File", "path"]] },
  move_note: { ask: "Move a note?", doing: "Moving a note", fields: [["From", "path"], ["To", "to_path"]] },
  write_note: { ask: "Write a note?", doing: "Writing a note", fields: [["Content", "text"]] },
  memory_write: { ask: "Write a note?", doing: "Saving to memory", fields: [["Content", "text"]] },
  memory_edit_head: { ask: "Change a line of your memory?", doing: "Changing your memory" },
  web_fetch: { ask: "Read a web page?", doing: "Reading a web page", fields: [["Address", "url"]] },
  WebFetch: { ask: "Read a web page?", doing: "Reading a web page", fields: [["Address", "url"]] },
  web_search: { ask: "Search the web?", doing: "Searching the web", fields: [["Search", "query"]] },
  ntfy_post: { ask: "Send a phone alert?", doing: "Sending a phone alert", fields: [["To", "url"]] },
  create_standing_task: { ask: "File a standing task?", doing: "Filing a standing task" },
};
