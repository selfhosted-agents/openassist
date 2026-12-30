---
title: Your first ten minutes
description: Choose a model, add a connector, try its example, see an approval card.
---

# Your first ten minutes

With your account made, this is the short path; [First run](first-run.md) has every step.

1. **Choose a model.** In setup step 3 paste a provider key, or pick **Ollama on this machine**. OpenAssist does not
   install or start Ollama and loads no model: it finds one already running. A test message must be answered before
   the model counts.
2. **Say hello.** Open **Chat** and ask "What can you do for me here?". The line under the answer shows the model,
   seconds, tokens and cost; a model on this machine reads $0.00.
3. **Add a connector.** Open **Connectors > Marketplace**, install **Filesystem** and pick a folder, **read-write** so it can create
   files.
4. **Try its example.** The installed connector's card says **Try asking** under its name and gives one or two asks. Type
   one into Chat.
5. **See an approval card.** Reads run; a write asks first, so Filesystem's second example, creating a file, files a card
   with the exact action. **Allow once** runs that call and nothing else; **Deny** closes it. With no connector, set the
   composer's **Mode** to **Manual** to see a card for any edit.

[Approvals and tool settings](../manual/approvals.md) covers every button.
