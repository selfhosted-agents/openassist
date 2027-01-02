-- What replaced a struck claim, and where: a search can say "replaces <old>, changed <day> in chat <id8>" on the live claim, and a question about the past can name the chat.
--
-- `successor_id` is the id of the claim a curation strike names as the one that replaced the line (`superseded by <note>, claim <id>, chat <id8>: corrected`), `changed_in` the eight
-- characters of the chat it came from and `change_why` `corrected` (the owner's own words) or `newer` (an extracted claim); all '' on a live line or an older reason that names none.
-- The strike's day is `struck_on` (migration 154).
--
-- DERIVED (CLAUDE.md invariant 7), from the strike line's own text. Owner: the indexer (`core.memory.adapters.index._reindex_claims`), on every reindex and write of a note; reader:
-- `search_claims`. Retention and footprint: those of the claim row, three short words. The rows are emptied and `serve` refills them at start
-- (`core.memory.adapters.index.backfill_claims`), as migrations 114, 145 and 154 did.
ALTER TABLE claims ADD COLUMN successor_id TEXT NOT NULL DEFAULT '';
ALTER TABLE claims ADD COLUMN changed_in TEXT NOT NULL DEFAULT '';
ALTER TABLE claims ADD COLUMN change_why TEXT NOT NULL DEFAULT '';
DELETE FROM claims;
