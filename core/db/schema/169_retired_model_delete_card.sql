-- The card that asked to delete a model (`MODEL:delete`) no longer exists either: nothing files it, and nothing acts on one that is there.
-- The trigger from 119 refuses to insert a retired kind whoever writes the row; SQLite cannot change a trigger, so it is dropped and made
-- again with the third kind. Rows already there stay as history, and a pending one is withdrawn when the console starts. The list is
-- `core.security.audit.RETIRED_RULES`, and a test holds the two together.

DROP TRIGGER IF EXISTS approvals_retired_kinds;
CREATE TRIGGER approvals_retired_kinds
BEFORE INSERT ON approvals
WHEN NEW.rule IN ('MCP:install', 'PLUGIN:spec', 'MODEL:delete')
BEGIN
  SELECT RAISE(ABORT, 'this kind of approval is retired: nothing files it any more');
END;
